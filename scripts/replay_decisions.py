"""Replay immutable decision responses through the compiler and real local PPTX QA, in order."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
from types import SimpleNamespace

from openpyxl import load_workbook
from pptx import Presentation

from adaptive_document_agent.agent.decision_checkpoint import read_candidate
from adaptive_document_agent.agent.decision_disclosures import CoveragePatch, EvidenceRepair, ScopedPatch, revise_disclosures
from adaptive_document_agent.agent.decision_patch import Revision, revise
from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.decision import (
    DecisionAgenda, DecisionFocus, DecisionReview, DisclosureFocus, FittedCopy, SemanticReview,
)
from adaptive_document_agent.services.company_summary import require_verified_introduction
from adaptive_document_agent.services.decision_compiler import compile_record, diagnostic_preview, restore
from adaptive_document_agent.services.decision_evidence import catalogue, digest, require_review
from adaptive_document_agent.services.decision_references import points
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
from scripts.run_live_checkpoint import export_verified


def read(path):
    return json.loads(path.read_bytes())


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def check(condition, message):
    if not condition:
        raise ValueError(message)


def compare_tables(payload,record,views):
    deck = Presentation(io.BytesIO(payload))
    compared = {}
    check(set(views)==set(record['audit']['exhibits']),'Incomplete review exhibit directory.')
    for key,item in record['audit']['exhibits'].items():
        page = item['slide']
        slide = deck.slides[page-1]
        check(slide.name=='composed_decision_'+key,'Changed exhibit position.')
        actual = [[[c.text for c in row.cells] for row in s.table.rows] for s in slide.shapes if s.has_table]
        review = views[key]
        check(actual==([review['native_table']] if 'native_table' in review else []),
              f'Exported and reviewed cells differ on slide {page}.')
        if actual:
            compared[key] = dict(slide=page,authored=item['authored'],grid_sha256=digest(actual[0]),
                                 printed_symbols=review.get('printed_symbols',[]))
    return compared


def verify_history(root, manifest, source):
    check(source.document.sha256 == manifest['source_sha256'], 'History belongs to another PDF.')
    history = []
    for path in root.glob('decision-*/live/run_summary.json'):
        meta = read(path)
        if (meta.get('original_sha256')==source.document.sha256 and meta.get('status')=='failed'
                and meta.get('mode')=='live_decision_edition' and meta.get('model')==manifest['model']):
            history.append((meta['started_at'],path.parent.parent.name))
    check([name for _,name in sorted(history)]==list(manifest['runs']), 'Incomplete or unordered failure inventory.')
    records = {}
    for name, spec in manifest['runs'].items():
        folder = root/name/'live'
        meta = read(folder/'run_summary.json')
        paths = {p.name:p for p in folder.glob('*.json') if p.name not in ('run_summary.json','llm_usage.json')}
        check(set(paths)==set(spec['files']), f'Archive changed in {name}.')
        resumed = meta.get('decision_review_resumed',False)
        check(meta['llm_calls']==len(paths)-int('compiled.json' in paths)+len(spec.get('missing',[])),
              'Unaccounted model call.')
        check(not resumed or 'compiled.json' in paths,'Missing review checkpoint.')
        records[name] = {}
        for filename, expected in spec['files'].items():
            path = paths[filename]
            check(sha256(path.read_bytes()).hexdigest()==expected, f'Changed response {name}/{filename}.')
            data = read(path)
            if filename=='compiled.json':
                check(data['record']['source_sha256']==source.document.sha256,'Foreign compiled draft.')
                records[name]['CompiledCheckpoint']=path
                continue
            op = data['operation']
            check(op in {'DisclosureFocus','DecisionFocus','DecisionDraft','FittedCopy','DecisionReview',
                         'SemanticReview','DecisionAgenda'},
                  'Unknown archived response type.')
            check(op not in records[name], 'Ambiguous duplicate archived response.')
            if op != 'DecisionDraft':
                check(data['source_sha256']==source.document.sha256, 'Mismatched model evidence.')
            records[name][op] = path
    return records


def proposal(files, schema):
    path = files.get(schema.__name__)
    return schema.model_validate(read(path)['proposal']) if path else None


def refs(draft, focus):
    pages = {n for _,p in points(draft) for n in p.context_pages}
    pages.update(n for e in draft.exhibits for n in e.context_pages)
    if focus:
        pages.update(focus.pages)
    return pages


def compile_case(source, name, records, spec, folder, stats):
    def candidate(key):
        return read_candidate(records[key]['DecisionDraft'], source)
    files = records[name]
    if 'CompiledCheckpoint' in files and 'DecisionDraft' not in files:
        check(set(files) in ({'CompiledCheckpoint','DecisionReview'},{'CompiledCheckpoint','SemanticReview'}),'Incomplete review-only archive.')
        parent = read(files['CompiledCheckpoint'])
        review = proposal(files,SemanticReview) or proposal(files,DecisionReview)
        save(folder/'original-compiled.json',parent)
        save(folder/'historical-review.json',review.model_dump())
        check('coverage_patch' in spec,'Unresolved historical coverage rejection.')
        model = EvidenceRepair if 'topics' in spec['coverage_patch'] else CoveragePatch
        if isinstance(review,SemanticReview):
            model = ScopedPatch
        patch = model.model_validate(spec['coverage_patch'])
        checkpoint = revise_disclosures(source,parent,review,patch)
        stats.update(original_compiled=True,original_focus_available=True,historical_review='rejected',
                     parent=patch.parent,verdict=patch.verdict,revised_points=len(patch.points),
                     revised_exhibits=len(patch.exhibits),disclosures=checkpoint['record']['disclosure_locations'])
        return checkpoint
    draft = candidate(name)
    focus = proposal(files,DecisionAgenda) or proposal(files,DisclosureFocus) or proposal(files,DecisionFocus)
    fitted = proposal(files,FittedCopy)
    review = proposal(files,SemanticReview) or proposal(files,DecisionReview)
    rows = catalogue(source)
    baseline = compile_record(source,draft,rows,refs(draft,focus),focus=focus,
                              legacy=not isinstance(focus,DisclosureFocus),fitted=fitted)
    restore(source,baseline)
    save(folder/'original-compiled.json',baseline)
    stats['original_compiled'] = True
    stats['original_focus_available'] = focus is not None
    stats['applied_copy_edits'] = baseline['record']['fitted_fields']
    if review:
        save(folder/'historical-review.json',review.model_dump())
        try:
            require_review(draft,review)
        except ValueError:
            stats['historical_review'] = 'rejected'
            check(not review.accepted and not review.coverage_complete
                  and review.evidence_supported and review.language_correct
                  and sorted(review.supported_exhibits)==list(range(1,len(draft.exhibits)+1)),
                  'Unresolved independent evidence, exhibit or language rejection.')
            check(spec.get('edits') and spec.get('focus_from'), 'Unresolved coverage rejection.')
        else:
            stats['historical_review'] = 'accepted'
    if not spec.get('edits'):
        return baseline
    edits = [Revision.model_validate(row) for row in spec['edits']]
    revised = revise(draft,edits,candidate)
    if spec.get('focus_from'):
        focus = proposal(records[spec['focus_from']], DecisionFocus)
    check(focus and focus.relevant, 'Revisions require an actual, relevant preflight.')
    checkpoint = compile_record(source,revised,rows,refs(revised,focus),focus=focus,legacy=True,reused=True)
    check(checkpoint['checksum']!=baseline['checksum'], 'No effective revision.')
    if review:
        check(revised.exhibits==draft.exhibits and refs(revised,focus=None)>refs(draft,focus=None),
              'Coverage repair must preserve all exhibits and add visible sources.')
    stats['revisions'] = spec['edits']
    stats['scope_from'] = spec.get('focus_from',name)
    return checkpoint


def inspect_preview(result, folder, expected):
    from adaptive_document_agent.services.summary_pagination import item_locations
    report = read(folder/'pptx_qa.json')
    check(report['facts_preserved'] and report['status']=='passed','Presentation QA did not pass.')
    deck = Presentation(folder/'unreviewed-preview.pptx')
    actual = len(deck.slides)
    summary = item_locations(deck)
    check(actual==report['slide_count']==expected and actual<=20,
          f'Expected {expected} physical slides, saved {actual}, rendered {report["slide_count"]}. '
          f'Introduction on slides {sorted(summary)}.')
    check(result.presentation_slide_counts['data_index']==0,'Unexpected appendix.')
    counts, tables = {}, []
    for i, slide in enumerate(deck.slides,1):
        if any(shape.has_table for shape in slide.shapes):
            tables.append(i)
        for shape in slide.shapes:
            if not shape.has_chart:
                continue
            counts[i] = counts.get(i,0)+1
            chart = shape.chart
            book = load_workbook(io.BytesIO(chart.part.chart_workbook.xlsx_part.blob), data_only=True)
            values = list(book.active.values)[1:]
            check([v[0] for v in values]==[c.label for c in chart.plots[0].categories]
                  and tuple(v[1] for v in values)==tuple(chart.series[0].values),
                  f'Embedded chart workbook differs on slide {i}.')
    check(max(counts.values(),default=0)>=2, 'Missing same-page comparison.')
    return dict(slides=actual,introduction=summary,charts=counts,table_pages=tables,qa=report['status'],
                qa_issues=len(report['issues']),appendix=0)


def preview_for_review(source, raw, args):
    """Reopen a newly compiled draft, render offline and bind the pending review."""
    from adaptive_document_agent.agent.decision_edition import offline_request_digest, review_inputs
    from adaptive_document_agent.services.decision_assurance import check_dated_copy

    folder = args.output / 'offline'
    folder.mkdir(exist_ok=False)
    stats = dict(mode='offline_review', status='running', publication_approved=False,
                 calls=0, source=sha256(raw).hexdigest())
    try:
        check(source.document.sha256 == stats['source'], 'Source changed before preview.')
        checkpoint = read(args.output / 'compiled.json')
        draft, rows, record = restore(source, checkpoint)
        check_dated_copy(draft, rows, record['numeric_bindings'])
        packet = review_inputs(source, draft, rows, record)
        save(folder / 'compiled.json', checkpoint)
        stats.update(checksum=checkpoint['checksum'], audit=record['audit'],
                     packet_sha256=digest(packet), request_sha256=offline_request_digest(packet),
                     physical_pages=sorted(packet['physical_pages']))
        preview = source.model_copy(deep=True)
        with diagnostic_preview(preview, checkpoint):
            export_verified(preview, raw, SimpleNamespace(output=folder, render_module=args.render_module,
                            render_node=args.render_node), diagnostic=True)
        stats.update(inspect_preview(preview, folder, record['audit']['counts']['total']))
        stats['tables'] = compare_tables((folder / 'unreviewed-preview.pptx').read_bytes(),
                                         record, packet['visible_exhibits'])
        check(preview.decision_edition is None and preview.observations == source.observations
              and preview.analysis_results == source.analysis_results, 'Preview changed the input evidence.')
        stats.update(status='passed', next_operation='SemanticReview')
    except Exception as exc:
        stats.update(status='failed', error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        save(folder / 'replay.json', stats)
    return stats


def run(args):
    args.output.mkdir(parents=True,exist_ok=False)
    manifest = read(args.history)
    summary = dict(status='running', mode='offline', calls=0, publication_approved=False, cases=[])
    target = args.output/'replay.json'
    stage = 'inventory'
    try:
        save(args.output/'history.json',manifest)
        source = PipelineResult.model_validate_json(args.checkpoint.read_bytes())
        raw = args.pdf.read_bytes()
        check(source.document.sha256==sha256(raw).hexdigest() and is_complete(source)
              and not source.decision_edition, 'Need an original completed, matching checkpoint.')
        records = verify_history(args.root, manifest, source)
        summary.update(source=source.document.sha256,
                       responses=sum(len(r.keys()-{'CompiledCheckpoint'}) for r in records.values()))
        require_verified_introduction(source)
        PresentationPlanValidator().validate(source.presentation_plan,source)
        for i,(name,spec) in enumerate(manifest['runs'].items(),1):
            folder = args.output/f'{i:02}'
            folder.mkdir()
            result = source.model_copy(deep=True)
            stats = dict(name=name, status='running', operations=[op for op in records[name]
                         if op!='CompiledCheckpoint'],missing=spec.get('missing',[]))
            summary['cases'].append(stats)
            stage = f'{name} / compile'
            print(stage,flush=True)
            save(target,summary)
            checkpoint = compile_case(result,name,records,spec,folder,stats)
            save(folder/'compiled.json',checkpoint)
            checkpoint = read(folder/'compiled.json')
            draft,_,record = restore(result,checkpoint)
            stats.update(checksum=checkpoint['checksum'],priorities=record.get('coverage_locations',[]),
                         templates=record['templates'],bindings=len(record['numeric_bindings']))
            if 'audit' in record:
                stats['audit']=record['audit']
            stage = f'{name} / render'
            save(target,summary)
            with diagnostic_preview(result,checkpoint):
                export_verified(result,raw,SimpleNamespace(output=folder,render_module=None,render_node=None),
                                diagnostic=True)
            stage = f'{name} / inspect'
            expected = 2+len(draft.pages)+record['page_budget']['reserved_introduction']
            stats.update(inspect_preview(result,folder,expected))
            check(result.decision_edition is None and source.observations==result.observations
                  and source.analysis_results==result.analysis_results, 'Source changed on replay.')
            stats['status']='passed'
            print(f"{name} passed, {stats['slides']} slides",flush=True)
            save(target,summary)
        check(summary['cases'], 'Empty failure inventory.')
        summary['status']='passed'
    except Exception as exc:
        summary.update(status='failed',stage=stage,error_type=type(exc).__name__,error=str(exc))
        if summary['cases']:
            summary['cases'][-1]['status']='failed'
        raise
    finally:
        save(target,summary)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('root','history','pdf','checkpoint','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    run(parser.parse_args())
