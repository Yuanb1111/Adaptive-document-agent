"""Replay an archived schema rejection up to the last available real answer."""
import argparse
import hashlib
import json
from pathlib import Path

from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.decision import Disclosure
from adaptive_document_agent.services.company_summary import require_verified_introduction
from adaptive_document_agent.services.decision_agenda import (
    agenda_checkpoint, migrate_agenda, restore_agenda, writer_inputs,
)
from adaptive_document_agent.services.decision_evidence import catalogue
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator


def read(path):
    return json.loads(path.read_bytes())


def save(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')


def run(args):
    args.output.mkdir(parents=True,exist_ok=False)
    summary = dict(mode='offline_preflight',status='running',calls=0,approved=False)
    try:
        source = PipelineResult.model_validate_json(args.checkpoint.read_bytes())
        meta = read(args.archive/'run_summary.json')
        usage = read(args.archive/'llm_usage.json')
        actual = hashlib.sha256(args.pdf.read_bytes()).hexdigest()
        if not (source.document.sha256==actual==meta['original_sha256'] and is_complete(source)
                and not source.decision_edition and meta['status']=='failed'
                and meta['mode']=='live_decision_edition' and meta['llm_calls']==len(usage)==1
                and usage[0]['operation']=='DecisionAgenda' and usage[0]['status']=='invalid_format'
                and usage[0]['resolved_model']==meta['model']):
            raise ValueError('Expected a matching PDF, completed analysis and a failed real preflight.')
        require_verified_introduction(source)
        PresentationPlanValidator().validate(source.presentation_plan,source)
        diagnostic, = args.archive.glob('structured-error-*.json')
        raw = diagnostic.read_bytes()
        archive_hash = hashlib.sha256(raw).hexdigest()
        if archive_hash!=args.sha256:
            raise ValueError('Changed archived model output.')
        archived = json.loads(raw)
        if archived['operation']!='DecisionAgenda':
            raise ValueError('Wrong archived operation.')
        response, = [e['response'] for e in archived['errors'] if e.get('response')]
        payload = json.loads(response)
        focus = migrate_agenda(payload,args.qualitative)
        rows = catalogue(source)
        report = agenda_checkpoint(source,rows,focus,archive_hash)
        # Rebuild the actual writer inputs across the JSON boundary, never synthesize a draft.
        verified = restore_agenda(source,rows,json.loads(json.dumps(report)))
        inputs = writer_inputs(source,rows,verified)
        numeric = [t for t in verified.disclosures if isinstance(t,Disclosure)]
        summary.update(status='passed',source_sha256=actual,archive_sha256=archive_hash,
                       archive=str(diagnostic),model=meta['model'],response_count=1,
                       quantitative=len(numeric),qualitative=args.qualitative,
                       series=sum(len(t.series) for t in numeric),references=sum(len(t.references) for t in numeric),
                       paragraph_candidates=len(inputs['source_paragraphs']),
                       pages=sorted(inputs['additional_context']),checksum=report['checksum'],
                       next_operation='DecisionDraft')
        save(args.output/'agenda.json',report)
    except Exception as exc:
        summary.update(status='failed',error_type=type(exc).__name__,error=str(exc))
        raise
    finally:
        save(args.output/'replay.json',summary)
        print(json.dumps(summary,ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('archive','checkpoint','pdf','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--qualitative',type=int,required=True,nargs='+')
    run(parser.parse_args())
