"""Replay a real draft against its preflight. Never create or inherit a review."""
import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from pydantic import Field

from adaptive_document_agent.agent.decision_checkpoint import read_candidate
from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.decision import DecisionDraft, ReaderCopy, Copy
from adaptive_document_agent.services.company_summary import require_verified_introduction
from adaptive_document_agent.services.decision_agenda import restore_agenda, writer_inputs
from adaptive_document_agent.services.decision_compiler import (
    compile_record, diagnostic_preview, restore, source_pages,
)
from adaptive_document_agent.services.decision_evidence import catalogue, digest, limits_with_introduction
from adaptive_document_agent.services.decision_references import TOKEN, materialize, points
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
from scripts.replay_decisions import check, inspect_preview, read, save
from scripts.run_live_checkpoint import export_verified


class PointEdit(ReaderCopy):
    text: Copy
    add_pages: list[int] = Field(default_factory=list)


class DraftEdits(ReaderCopy):
    draft_sha256: str
    agenda_checksum: str
    reason: Copy
    points: dict[str,PointEdit]


def tokenize(source,proposal,rows):
    """Resolve every archived literal before considering separately recorded copy edits."""
    bound = proposal.model_copy(deep=True)
    templates = materialize(source,bound,rows,source_pages(source))
    original = dict(points(proposal))
    added = {}
    for key,point in points(bound):
        if id(point) in templates:
            point.text = templates[id(point)]
            extra = Counter(TOKEN.findall(point.text)) - Counter(TOKEN.findall(original[key].text))
            if extra:
                added[key] = list(extra.elements())
    return bound,added


def revise_copy(bound,changes,draft_hash,agenda_checksum,allowed):
    """Preserve all existing links and references in order. Only add pages already read."""
    check(changes.draft_sha256==draft_hash and changes.agenda_checksum==agenda_checksum,
          'The copy corrections belong to a different draft or preflight.')
    revised = bound.model_copy(deep=True)
    index = dict(points(revised))
    for key,edit in changes.points.items():
        check(key in index and set(edit.add_pages)<=set(allowed),'Unknown point or unread page.')
        target = index[key]
        tokens = iter(TOKEN.findall(edit.text))
        check(all(ref in tokens for ref in TOKEN.findall(target.text)),
              f'Copy change removes or rearranges original evidence at {key}.')
        target.text = edit.text
        target.context_pages = list(dict.fromkeys(target.context_pages+edit.add_pages))
    return DecisionDraft.model_validate(revised.model_dump())


def verify_writer_budget(source,agenda,original_checksum,archive):
    """Allow only a known page-reservation change on an otherwise identical writer packet."""
    if original_checksum==agenda['checksum']:
        return
    check(archive is not None,'A changed budget requires the original writer preflight.')
    previous = read(archive)
    legacy = limits_with_introduction(source,len(source.presentation_plan.company.summary_pages))
    basis = dict(agenda['basis'],budget=legacy)
    check(digest(basis)==original_checksum and
          previous==dict(agenda,basis=basis,checksum=original_checksum),
          'Writer inputs changed beyond the introduction reservation.')


def run(args):
    args.output.mkdir(parents=True,exist_ok=False)
    stats = dict(mode='offline_draft',calls=0,status='running',publication_approved=False)
    try:
        source = PipelineResult.model_validate_json(args.checkpoint.read_bytes())
        raw = args.pdf.read_bytes()
        agenda = read(args.agenda)
        meta = read(args.draft.parent/'run_summary.json')
        usage = read(args.draft.parent/'llm_usage.json')
        original = sha256(args.draft.read_bytes()).hexdigest()
        check(source.document.sha256==sha256(raw).hexdigest()==meta['original_sha256']
              and is_complete(source) and not source.decision_edition
              and original==args.sha256 and meta['status']=='failed'
              and meta['mode']=='live_decision_edition' and meta['decision_agenda_resumed']
              and meta['llm_calls']==len(usage)==1 and usage[0]['operation']=='DecisionDraft'
              and usage[0]['status']=='success' and usage[0]['resolved_model']==meta['model'],
              'Expected the original PDF, completed analysis, preflight and archived draft.')
        require_verified_introduction(source)
        PresentationPlanValidator().validate(source.presentation_plan,source)
        rows = catalogue(source)
        focus = restore_agenda(source,rows,agenda)
        verify_writer_budget(source,agenda,meta['agenda_checksum'],args.archived_agenda)
        context = writer_inputs(source,rows,focus)['additional_context']
        proposal = read_candidate(args.draft,source)
        stats.update(archive=str(args.draft),draft_sha256=original,source_sha256=source.document.sha256,
                     agenda_checksum=agenda['checksum'],writer_agenda_checksum=meta['agenda_checksum'],
                     model=meta['model'])
        bound,added = tokenize(source,proposal,rows)
        save(args.output/'bound.json',bound.model_dump())
        stats.update(bound_literals=added)
        revised = bound
        if args.edits:
            changes = DraftEdits.model_validate_json(args.edits.read_bytes())
            revised = revise_copy(bound,changes,original,meta['agenda_checksum'],context)
            save(args.output/'edits.json',changes.model_dump())
            stats.update(edited_points=list(changes.points),reason=changes.reason)
        checkpoint = compile_record(source,revised,rows,context,focus=focus,reused=True)
        path = args.output/'compiled.json'
        save(path,checkpoint)
        checkpoint = read(path)
        draft,_,record = restore(source,checkpoint)
        stats.update(checksum=checkpoint['checksum'],audit=record['audit'],
                     disclosures=record['disclosure_locations'],
                     layouts=[[old.layout,new.layout] for old,new in zip(proposal.exhibits,draft.exhibits,strict=True)])
        preview = source.model_copy(deep=True)
        with diagnostic_preview(preview,checkpoint):
            export_verified(preview,raw,SimpleNamespace(output=args.output,render_module=None,render_node=None),
                            diagnostic=True)
        stats.update(inspect_preview(preview,args.output,record['audit']['counts']['total']))
        check(preview.decision_edition is None and preview.observations==source.observations
              and preview.analysis_results==source.analysis_results,'Preview changed the input evidence.')
        stats.update(status='passed',next_operation='SemanticReview')
    except Exception as exc:
        stats.update(status='failed',error_type=type(exc).__name__,error=str(exc))
        raise
    finally:
        save(args.output/'replay.json',stats)
        print({k:v for k,v in stats.items() if k not in ('audit','disclosures')},flush=True)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('agenda','checkpoint','draft','pdf','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--edits',type=Path)
    parser.add_argument('--archived-agenda',type=Path,
                        help='Original writer preflight when migrating the old logical-page budget.')
    parser.add_argument('--sha256',required=True)
    run(parser.parse_args())
