"""Run or resume analysis with a real LLMGateway and the matching original PDF.

Credentials are read from the chosen environment file and never printed or saved.
Every invocation has one shared configurable deadline; no provider fallback.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from threading import Lock
from time import perf_counter
from uuid import uuid4

from dotenv import dotenv_values
from pydantic import SecretStr

from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.services.analysis_deadline import ANALYSIS_LIMIT_SECONDS, AnalysisDeadline
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings, PrivacyMode, ProviderName
from adaptive_document_agent.services.llm.credentials import DEFAULT_ENDPOINTS, provider_endpoint
from adaptive_document_agent.services.llm.exceptions import LLMTransportError
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.services.llm.usage import attempt_metadata
from adaptive_document_agent.services.pipeline_completion import is_complete


def export_verified(result, source_pdf, args):
    """Use the application's real export gates and retain renderings for review."""
    from adaptive_document_agent.services.export import export_pptx_with_report
    from adaptive_document_agent.services.presentation_rendering import ArtifactRenderer, configured_renderer
    base = (ArtifactRenderer(str(args.render_node), str(args.render_module))
            if args.render_node and args.render_module else configured_renderer())

    class CaptureRenderer:
        identity = base.identity
        coverage = getattr(base, 'coverage', ())
        calls = 0

        def render(self, payload, directory):
            pages = base.render(payload, directory)
            self.calls += 1
            destination = args.output / 'rendered' / f'pass-{self.calls}'
            destination.mkdir(parents=True, exist_ok=False)
            for number, page in enumerate(pages, 1):
                (destination / f'slide-{number:03}.png').write_bytes(page.png)
                (destination / f'slide-{number:03}.json').write_text(
                    json.dumps(page.layout, ensure_ascii=False, indent=2), encoding='utf-8')
            return pages

    verified = export_pptx_with_report(result, source_pdf=source_pdf, renderer=CaptureRenderer(),
                                      progress=lambda message: print(message, flush=True))
    target = args.output / 'analysis_presentation.pptx'
    target.write_bytes(verified.payload)
    (args.output / 'pptx_qa.json').write_text(json.dumps(verified.report.to_dict(),
        ensure_ascii=False, indent=2), encoding='utf-8')
    return dict(pptx=str(target.resolve()), visual_status=verified.report.status,
                slide_count=verified.report.slide_count,
                output_sha256=hashlib.sha256(verified.payload).hexdigest())


def settings_for(path: Path, provider: str, model: str) -> LLMSettings:
    file_values = dotenv_values(path)
    values = {**file_values, **os.environ}
    selected = ProviderName(provider)
    if selected == ProviderName.MOCK:
        raise ValueError('Live checkpoint execution forbids the mock provider')

    def configured(suffix):
        # A process-level provider override must never relabel another
        # provider's file-level credential or destination.
        for source in (os.environ, file_values):
            specific = source.get(f'{provider.upper()}_{suffix}')
            if specific:
                return specific
            if (source.get('LLM_PROVIDER') or '').lower() == provider:
                generic = source.get(f'LLM_{suffix}')
                if generic:
                    return generic
        return None

    key = configured('API_KEY')
    base_url = configured('BASE_URL')
    if selected == ProviderName.OPENAI and provider_endpoint(selected, base_url) != DEFAULT_ENDPOINTS[selected]:
        raise ValueError('OpenAI live runs require the direct OpenAI endpoint. '
                         'Use openai_compatible with separate credentials for a custom endpoint.')
    mode = ('local_only' if values.get('LOCAL_ONLY', 'false').lower() == 'true'
            else values.get('EXECUTION_MODE', 'auto').lower())
    if not key and selected not in {ProviderName.OLLAMA, ProviderName.OPENAI_COMPATIBLE}:
        raise ValueError('No credential configured for the selected provider')
    return LLMSettings(provider=selected, model=model, api_key=SecretStr(key) if key else None,
        base_url=base_url, privacy_mode=PrivacyMode(mode),
        timeout_seconds=float(values.get('LLM_TIMEOUT_SECONDS', '120')),
        discovery_workers=int(values.get('LLM_DISCOVERY_WORKERS', '4')),
        brief_initial_findings=int(values.get('LLM_BRIEF_INITIAL_FINDINGS', '7')),
        simple_task_reasoning=values.get('LLM_SIMPLE_TASK_REASONING', 'reduced'),
        openai_fast_mode=values.get('OPENAI_FAST_MODE', 'false'),
        presentation_strategy='retained_analysis')


def run(args) -> dict:
    strict_cold = getattr(args, 'strict_cold', False)
    if strict_cold and (not args.fresh or args.checkpoint is not None or args.provider != 'openai'):
        raise ValueError('--strict-cold requires --fresh with OpenAI and no checkpoint argument')
    source = None
    if not args.fresh:
        if args.checkpoint is None:
            raise ValueError('--checkpoint is required for a reporting continuation')
        source = PipelineResult.model_validate_json(args.checkpoint.read_bytes())
    raw_pdf = args.pdf.read_bytes()
    source_hash = hashlib.sha256(raw_pdf).hexdigest()
    if source is not None and source_hash != source.document.sha256:
        raise ValueError('Original PDF does not match the saved checkpoint')
    settings = settings_for(args.env, args.provider, args.model)
    overrides = {key: getattr(args, argument) for key, argument in (
        ('discovery_workers', 'workers'), ('brief_initial_findings', 'brief_findings'),
        ('openai_fast_mode', 'openai_fast_mode'), ('timeout_seconds', 'request_timeout_seconds'))
        if getattr(args, argument, None) is not None}
    if overrides:
        settings = settings.model_copy(update=overrides)
        settings = LLMSettings.model_validate(settings.model_dump())
    args.output.mkdir(parents=True, exist_ok=False)

    class DiagnosticGateway(LLMGateway):
        def _record(self, response, **kwargs):
            super()._record(response, **kwargs)
            if strict_cold and (response.usage is None or response.usage.cached_input_tokens != 0):
                raise RuntimeError('Strict cold start requires a confirmed zero cached input token count.')

        def generate_structured(self, messages, response_model, **kwargs):
            try:
                value = super().generate_structured(messages, response_model, **kwargs)
            except Exception as exc:
                chain, current = [], exc
                while current is not None:
                    if isinstance(current, LLMTransportError):
                        # Provider errors can echo credentials, including in
                        # nested response bodies. Keep only gateway metadata.
                        chain.append(dict(type=type(current).__name__, attempts=attempt_metadata(current.attempts)))
                        break
                    entry = dict(type=type(current).__name__, message=str(current))
                    response = getattr(current, 'response', None)
                    if response is not None:
                        entry['response'] = response.text
                    chain.append(entry)
                    current = current.__cause__
                target = args.output / f'structured-error-{len(self.usage):03}-{uuid4().hex[:8]}.json'
                target.write_text(json.dumps(dict(operation=response_model.__name__, errors=chain),
                    ensure_ascii=False, indent=2), encoding='utf-8')
                raise
            finally:
                save_summary()
            if response_model.__name__ in {'RetainedPageRevisions','PriorityPagePatch'}:
                prefix='copy-revisions' if response_model.__name__=='RetainedPageRevisions' else 'priority-patch'
                (args.output / f'{prefix}-{len(self.usage):03}-{uuid4().hex[:8]}.json').write_text(
                    value.model_dump_json(indent=2), encoding='utf-8')
            return value

    client = create_llm_client(settings, isolate_prompt_cache=True) if strict_cold else create_llm_client(settings)
    gateway = DiagnosticGateway(client, settings, cache_enabled=False)
    started = perf_counter()
    gateway.run_deadline = AnalysisDeadline(limit_seconds=args.analysis_timeout_seconds)
    summary = dict(started_at=datetime.now(timezone.utc).isoformat(),
        provider=settings.provider.value, model=settings.model, original_sha256=source_hash,
        openai_fast_mode=settings.openai_fast_mode,
        checkpoint=None if args.fresh else str(args.checkpoint), resume_supplied=source is not None,
        request_cache_enabled=False, strict_cold=strict_cold, request_timeout_seconds=settings.timeout_seconds,
        cloud_request_limit=gateway.discovery_workers,
        initial_brief_capacity=settings.brief_initial_findings,
        mode='live_fresh_pdf' if args.fresh else 'live_reporting_resume',
        limit_seconds=gateway.run_deadline.limit_seconds,
        limit_includes_pptx_qa=bool(args.export_pptx),
        status='running', complete=False)
    summary_lock = Lock()

    def save_summary():
        with summary_lock:
            summary['elapsed_seconds'] = round(perf_counter() - started, 3)
            summary['llm_calls'] = len(gateway.usage)
            summary['provider_cached_input_tokens'] = sum(u.get('cached_input_tokens') or 0 for u in gateway.usage)
            summary['missing_cache_metrics'] = sum(u.get('cached_input_tokens') is None for u in gateway.usage)
            (args.output / 'run_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
            (args.output / 'llm_usage.json').write_text(json.dumps(gateway.usage, ensure_ascii=False, indent=2), encoding='utf-8')

    def progress(stage):
        event = dict(elapsed_seconds=round(perf_counter() - started, 3), stage=stage,
                     llm_calls=len(gateway.usage))
        print(json.dumps(event, ensure_ascii=False), flush=True)
        with (args.output / 'progress.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + '\n')
        summary['stage'] = stage
        save_summary()

    try:
        if not args.skip_probe:
            progress('Checking the configured live model')
            gateway.generate_text([dict(role='user', content='Reply OK only.')], stage='diagnostic', max_tokens=64)
        progress('Analysing the original PDF from ingestion' if args.fresh
                 else 'Resuming the saved reporting checkpoint')
        from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
        result = DocumentOrchestrator(gateway).analyse_pdf(raw_pdf,
            resume=None if args.fresh else source, progress=progress)
        if strict_cold and (not gateway.usage or any(u.get('cached_input_tokens') != 0 for u in gateway.usage)):
            raise RuntimeError('Unverified or cached input in strict cold start.')
        ready = is_complete(result)
        summary.update(status=result.pipeline_state, pipeline_complete=ready,
            complete=ready and not args.export_pptx,
            failed_stage=result.failed_stage, failure_details=result.failure_details,
            timings_ms=result.timings_ms, stage_details_ms=result.stage_details_ms)
        (args.output / 'analysis_data.json').write_text(result.model_dump_json(indent=2), encoding='utf-8')
        (args.output / 'analysis_report.md').write_text(result.report_markdown, encoding='utf-8')
        if args.export_pptx and ready:
            gateway.run_deadline.check()
            progress('Exporting the complete report through native and rendered PowerPoint QA')
            summary.update(export_verified(result, raw_pdf, args))
            gateway.run_deadline.check()
            summary.update(complete=True, status='complete')
            (args.output / 'analysis_data.json').write_text(result.model_dump_json(indent=2), encoding='utf-8')
    except Exception as exc:
        summary.update(status='failed', complete=False, error_type=type(exc).__name__, error=str(exc))
        failed_calls = [u for u in gateway.usage if u['status'] == 'request_failed']
        if failed_calls:
            last = failed_calls[-1]
            summary.update(failed_stage=last['stage'], failed_operation=last['operation'],
                           failed_http_status=(last.get('attempts') or [{}])[-1].get('http_status'))
        if summary.get('pipeline_complete') and args.export_pptx:
            summary['failed_stage'] = 'pptx_export'
        reports = {}
        for name in ('financial_report', 'preflight_report', 'report'):
            value = getattr(exc, name, None)
            if value is not None:
                reports[name] = value.model_dump(mode='json') if hasattr(value, 'model_dump') else value.to_dict()
        if reports:
            (args.output / 'failure_qa.json').write_text(json.dumps(reports, ensure_ascii=False, indent=2), encoding='utf-8')
    finally:
        save_summary()
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--pdf', type=Path, required=True)
    parser.add_argument('--env', type=Path, required=True)
    parser.add_argument('--provider', required=True)
    parser.add_argument('--model', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--export-pptx', action='store_true')
    parser.add_argument('--fresh', action='store_true', help='Read only the original PDF; ignore checkpoints and start from ingestion without any saved analysis')
    parser.add_argument('--strict-cold', action='store_true', help='Isolate each OpenAI request and require zero reported cached input tokens')
    parser.add_argument('--analysis-timeout-seconds', type=float,
                        help=f'One shared attempt budget, 60–7200 seconds. Defaults to ANALYSIS_TIMEOUT_SECONDS or {ANALYSIS_LIMIT_SECONDS}.')
    parser.add_argument('--request-timeout-seconds', type=float,
                        help='Per-provider request timeout, capped by remaining analysis time. Defaults to LLM_TIMEOUT_SECONDS.')
    parser.add_argument('--workers', type=int, choices=range(1, 9), help='Shared cloud request limit (1–8); local and stateful clients remain serial')
    parser.add_argument('--openai-fast-mode', action=argparse.BooleanOptionalAction, default=None,
                        help='Request Fast for supported models on the direct OpenAI API. Pricing varies by model. '
                             'Use --no-openai-fast-mode for the project default. Overrides OPENAI_FAST_MODE.')
    parser.add_argument('--brief-findings', type=int, choices=range(3, 8), help='Initial material brief finding capacity (3–7), preserving reserved supplementary capacity')
    parser.add_argument('--skip-probe', action='store_true', help='Reuse an already verified connection; all analysis requests remain real')
    parser.add_argument('--render-node', type=Path)
    parser.add_argument('--render-module', type=Path)
    outcome = run(parser.parse_args())
    raise SystemExit(0 if outcome['complete'] else 1)
