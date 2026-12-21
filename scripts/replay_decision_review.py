"""Reproduce one rejected independent review and verify its scoped amendment offline."""
import argparse
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from adaptive_document_agent.agent.decision_disclosures import ScopedPatch,revise_disclosures
from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.decision import SemanticReview
from adaptive_document_agent.services.company_summary import require_verified_introduction
from adaptive_document_agent.services.decision_compiler import diagnostic_preview, restore
from adaptive_document_agent.services.decision_assurance import check_dated_copy
from adaptive_document_agent.services.decision_evidence import digest
from adaptive_document_agent.agent.decision_edition import offline_request_digest, review_inputs
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
from scripts.replay_decisions import check, compare_tables, inspect_preview, read, save
from scripts.run_live_checkpoint import export_verified


def load_rejection(args,source):
    folder=args.review.parent
    parent=read(folder/'compiled.json')
    previous=read(args.previous/'replay.json')
    check(previous['status']=='passed' and not previous['publication_approved']
          and previous['calls']==0 and previous['checksum']==parent['checksum']
          and read(args.previous/'compiled.json')==parent,
          'The preceding draft replay did not reproduce the rejected checkpoint.')
    meta=read(folder/'run_summary.json')
    usage=read(folder/'llm_usage.json')
    check(sha256(args.review.read_bytes()).hexdigest()==args.sha256,'Changed archived verdict.')
    archived=read(args.review)
    check(archived['operation']=='SemanticReview' and archived['parent']==parent['checksum']
          and archived['source_sha256']==meta['original_sha256']==source.document.sha256
          and meta['mode']=='live_decision_edition' and meta['decision_review_resumed']
          and meta['status']=='failed' and meta['llm_calls']==len(usage)==1
          and usage[0]['operation']=='SemanticReview' and usage[0]['status']=='success'
          and usage[0]['resolved_model']==meta['model'],'Missing matching independent review.')
    return parent,SemanticReview.model_validate(archived['proposal'])


def run(args):
    args.output.mkdir(parents=True,exist_ok=False)
    stats=dict(mode='offline_review',status='running',publication_approved=False,calls=0)
    try:
        raw=args.pdf.read_bytes()
        source=PipelineResult.model_validate_json(args.checkpoint.read_bytes())
        check(source.document.sha256==sha256(raw).hexdigest() and is_complete(source)
              and not source.decision_edition,'Invalid source checkpoint.')
        require_verified_introduction(source)
        PresentationPlanValidator().validate(source.presentation_plan,source)
        parent,review=load_rejection(args,source)
        patch=ScopedPatch.model_validate_json(args.patch.read_bytes())
        stats.update(parent=parent['checksum'],review_sha256=args.sha256,source=source.document.sha256,
                     review=str(args.review),patch_sha256=sha256(args.patch.read_bytes()).hexdigest())
        save(args.output/'patch.json',patch.model_dump())
        amended=revise_disclosures(source,parent,review,patch)
        path=args.output/'compiled.json'
        save(path,amended)
        checkpoint=read(path)
        draft,rows,record=restore(source,checkpoint)
        check_dated_copy(draft,rows,record['numeric_bindings'])
        packet = review_inputs(source,draft,rows,record)
        save(args.output/'review_checklist.json',packet['review_checklist'])
        stats.update(packet_sha256=digest(packet), request_sha256=offline_request_digest(packet),
                     checks=list(packet['review_checklist']))
        stats['chart_panels'] = {key: [dict(series=c['id'], label=c['label'], source_row=c['source_row'],
                                           caption=c['caption'], change=c['displayed_change'])
                                      for c in exhibit['charts']]
                                 for key, exhibit in packet['visible_exhibits'].items() if 'charts' in exhibit}
        count=len(parent['record']['disclosure_locations'])
        stats.update(checksum=checkpoint['checksum'],audit=record['audit'],corrections=[
            dict(finding=x.finding,topic=x.topic,locations=record['disclosure_locations'][count+i])
            for i,x in enumerate(patch.additions)])
        preview=source.model_copy(deep=True)
        with diagnostic_preview(preview,checkpoint):
            export_verified(preview,raw,SimpleNamespace(output=args.output,render_module=None,render_node=None),
                            diagnostic=True)
        stats.update(inspect_preview(preview,args.output,record['audit']['counts']['total']))
        stats['tables'] = compare_tables((args.output/'unreviewed-preview.pptx').read_bytes(),
                                         record,packet['visible_exhibits'])
        check(preview.decision_edition is None and preview.observations==source.observations
              and preview.analysis_results==source.analysis_results,'Source evidence changed.')
        stats.update(status='passed',next_operation='SemanticReview')
    except Exception as exc:
        stats.update(status='failed',error_type=type(exc).__name__,error=str(exc))
        raise
    finally:
        save(args.output/'replay.json',stats)
        print({k:v for k,v in stats.items() if k not in ('audit','introduction','corrections')},flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('pdf','checkpoint','previous','review','patch','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    run(parser.parse_args())
