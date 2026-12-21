"""Export a completed analysis locally without requesting a new presentation or review."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.services.pipeline_completion import is_complete
from scripts.run_live_checkpoint import export_verified


def run(args) -> dict:
    raw = args.pdf.read_bytes()
    result = PipelineResult.model_validate_json(args.checkpoint.read_bytes())
    if result.document.sha256 != sha256(raw).hexdigest():
        raise ValueError('The PDF does not match the saved analysis.')
    if not (is_complete(result) and result.presentation_plan and result.executive_brief):
        raise ValueError('A complete reviewed analysis and presentation plan are required.')
    args.output.mkdir(parents=True, exist_ok=False)
    summary = dict(mode='offline_export', source_sha256=result.document.sha256, llm_calls=0,
                   edition='decision' if result.decision_edition else 'standard')
    try:
        summary.update(export_verified(result, raw, args))
        summary.update(status='complete', counts=result.presentation_slide_counts)
    except Exception as exc:
        summary.update(status='failed', error_type=type(exc).__name__, error=str(exc))
        raise
    finally:
        (args.output / 'run_summary.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('pdf', 'checkpoint', 'output'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--render-node', type=Path)
    parser.add_argument('--render-module', type=Path)
    print(json.dumps(run(parser.parse_args()), ensure_ascii=False, indent=2))
