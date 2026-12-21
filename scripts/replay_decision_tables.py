"""Check a disputed cell review against the same compiled draft and actual offline export."""
import argparse
from hashlib import sha256
from pathlib import Path

from adaptive_document_agent.agent.decision_edition import review_inputs
from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.services.decision_compiler import diagnostic_preview, restore
from adaptive_document_agent.services.decision_evidence import digest, require_review
from adaptive_document_agent.services.decision_render import verify_saved
from adaptive_document_agent.services.pipeline_completion import is_complete
from scripts.replay_decisions import check, compare_tables, read, save
from scripts.replay_decision_review import load_rejection


def check_dispute(draft,record,review,compared):
    # The archived result must still fail. No edit, coerced verdict or simulated approval.
    try:
        require_review(draft,review,pages=record['pages'])
    except ValueError:
        pass
    else:
        raise ValueError('The archived decision was already publishable.')
    check(review.accepted and review.language_correct and review.coverage_complete
          and not review.evidence_supported and review.findings
          and all(f.severity=='minor' and f.category=='evidence' and f.physical_sources and f.authored_pages
                  and set(f.physical_sources)<=set(record['pages']) for f in review.findings),
          'Need a disputed minor evidence finding only.')
    missing = set(range(1,len(draft.exhibits)+1))-set(review.supported_exhibits)
    check(missing and sorted(review.supported_exhibits)==sorted(set(range(1,len(draft.exhibits)+1))-missing)
          and all(str(n) in compared for n in missing),'Unexpected unsupported exhibits.')
    disputed = {compared[str(n)]['authored']:compared[str(n)] for n in missing}
    check(set(disputed)=={p for f in review.findings for p in f.authored_pages},
          'Wrong scope for the disputed table.')
    for finding in review.findings:
        marks = {s['page'] for pos in finding.authored_pages for s in disputed[pos]['printed_symbols']}
        check(set(finding.physical_sources)<=marks,'No printed symbol proof for the disputed source.')


def run(args):
    args.output.mkdir(parents=True,exist_ok=False)
    stats = dict(mode='offline_table_review',status='running',publication_approved=False,calls=0)
    try:
        source = PipelineResult.model_validate_json(args.checkpoint.read_bytes())
        check(source.document.sha256==sha256(args.pdf.read_bytes()).hexdigest() and is_complete(source)
              and not source.decision_edition,'Invalid source checkpoint.')
        parent,review = load_rejection(args,source)
        draft,rows,record = restore(source,parent)
        payload = (args.previous/'unreviewed-preview.pptx').read_bytes()
        qa = read(args.previous/'pptx_qa.json')
        check(qa['status']=='passed' and qa['facts_preserved']
              and qa['output_sha256']==sha256(payload).hexdigest(),'Unverified prior export.')
        with diagnostic_preview(source,parent):
            verify_saved(payload,source)
        packet = review_inputs(source,draft,rows,record)
        views = packet['visible_exhibits']
        compared = compare_tables(payload,record,views)
        check_dispute(draft,record,review,compared)
        check(not source.decision_edition and parent['record']['review'] is None and
              read(args.previous/'compiled.json')==parent,'Changed the rejected checkpoint.')
        save(args.output/'visible_exhibits.json',views)
        save(args.output/'compiled.json',parent)
        stats.update(status='passed',checksum=parent['checksum'],review_sha256=args.sha256,
                     source=source.document.sha256,preview_sha256=qa['output_sha256'],
                     tables=compared,packet_sha256=digest(packet),next_operation='SemanticReview')
    except Exception as exc:
        stats.update(status='failed',error_type=type(exc).__name__,error=str(exc))
        raise
    finally:
        save(args.output/'replay.json',stats)
        print(stats,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('pdf','checkpoint','previous','review','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    run(parser.parse_args())
