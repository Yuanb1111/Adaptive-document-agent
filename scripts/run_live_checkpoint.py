"""Run or resume analysis with a real LLMGateway and the matching original PDF.

Credentials are read from the chosen environment file and never printed or saved.
Every invocation has one shared configurable deadline; no provider fallback.
"""
import argparse
from datetime import datetime, timezone
from decimal import Decimal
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


def sponsored_upload(settings: LLMSettings, raw_pdf: bytes) -> LLMSettings:
    """Use the operator upload policy and its shared document ledger for a real run."""
    from adaptive_document_agent.services.llm.sponsored import LUNA, bind_upload, sponsored_settings

    if settings.privacy_mode == PrivacyMode.LOCAL_ONLY:
        raise ValueError('Local Only mode forbids sponsored cloud requests')
    if (settings.provider != ProviderName.OPENAI or settings.model != LUNA or not settings.api_key
            or settings.openai_fast_mode or settings.stage_models
            or provider_endpoint(settings.provider, settings.base_url) != DEFAULT_ENDPOINTS[ProviderName.OPENAI]):
        raise ValueError('--sponsored requires direct OpenAI with the Standard Luna base model')
    policy = sponsored_settings(settings.api_key.get_secret_value())
    return bind_upload(policy.model_copy(update=dict(
        discovery_workers=settings.discovery_workers,
        timeout_seconds=settings.timeout_seconds,
        brief_initial_findings=settings.brief_initial_findings,
        stop_on_first_error=settings.stop_on_first_error,
    )), raw_pdf)


def export_verified(result, source_pdf, args, *, diagnostic=False):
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
    target = args.output / ('unreviewed-preview.pptx' if diagnostic else 'analysis_presentation.pptx')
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


def verify_replay_request(replay, source_hash, checkpoint_hash, messages):
    """Match the current request to the successful offline run before a paid review."""
    from adaptive_document_agent.agent.decision_edition import review_request_digest
    actual = review_request_digest(messages)
    if (replay.get('mode') != 'offline_review' or replay.get('status') != 'passed'
            or replay.get('qa') != 'passed' or replay.get('calls') != 0
            or replay.get('publication_approved') is not False
            or replay.get('source') != source_hash or replay.get('checksum') != checkpoint_hash
            or replay.get('request_sha256') != actual):
        raise ValueError('The review request does not match a successful offline replay.')
    return actual


def check_staged_request(operation, steps, preview, allow_repair):
    sequence = ('DecisionAgenda', 'DecisionDraft', 'SemanticReview')
    if (allow_repair is not False or len(steps) >= len(sequence)
            or operation != sequence[len(steps)] or (operation == 'SemanticReview' and preview is None)):
        raise ValueError('Staged execution allows one preflight, one draft and one previewed review only.')


def receipt_estimate(usage):
    """Show this invocation separately from the document's cumulative commitments."""
    rows = [u for u in usage if not u.get('cache_hit')]
    priced = [u for u in rows if u.get('cost_currency') == 'USD' and u.get('estimated_cost') is not None]
    amounts = {}
    for entry in priced:
        model = entry.get('resolved_model') or entry['model']
        amounts[model] = amounts.get(model, Decimal()) + Decimal(str(entry['estimated_cost']))
    return dict(run_estimated_usd=float(sum(amounts.values(), Decimal())),
                run_estimated_usd_by_model={k: float(v) for k, v in amounts.items()},
                run_priced_calls=len(priced), run_unpriced_calls=len(rows) - len(priced))


def run(args) -> dict:
    if receipt := getattr(args, 'simulation_receipt', None):
        from scripts.simulate_guided_export import require_receipt
        if getattr(args, 'report_outline', None) != 'investment-review':
            raise ValueError('The guided simulation must match the selected report outline.')
        require_receipt(receipt)
    strict_cold = getattr(args, 'strict_cold', False)
    decision_only = getattr(args, 'decision_only', False)
    seed_path = getattr(args, 'decision_seed', None)
    resume_path = getattr(args, 'decision_resume', None)
    agenda_path = getattr(args, 'decision_agenda', None)
    if agenda_path and (not decision_only or seed_path or resume_path):
        raise ValueError('--decision-agenda requires --decision-only without a seed or compiled draft.')
    repair_path = getattr(args,'decision_repair',None)
    replay_path = getattr(args, 'decision_replay', None)
    staged = getattr(args, 'decision_staged', False)
    if staged and (not decision_only or not args.skip_probe or not args.export_pptx or
                   any((seed_path, resume_path, agenda_path, repair_path, replay_path))):
        raise ValueError('--decision-staged requires --decision-only --skip-probe --export-pptx and no prior draft.')
    if replay_path and (not resume_path or repair_path or not args.skip_probe):
        raise ValueError('--decision-replay requires --decision-resume and --skip-probe without a repair.')
    replay = json.loads(replay_path.read_bytes()) if replay_path else None
    if replay_path and not isinstance(replay, dict):
        raise ValueError('Expected an offline replay record.')
    if repair_path and not resume_path:
        raise ValueError('--decision-repair requires a paired --decision-resume checkpoint.')
    active_checkpoint = None
    if resume_path and (not decision_only or seed_path):
        raise ValueError('--decision-resume requires --decision-only without --decision-seed')
    if seed_path and not decision_only:
        raise ValueError('--decision-seed requires --decision-only')
    if decision_only and args.fresh:
        raise ValueError('--decision-only requires a completed checkpoint')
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
    if decision_only:
        settings = settings.model_copy(update={'stop_on_first_error': True})
    overrides = {key: getattr(args, argument) for key, argument in (
        ('discovery_workers', 'workers'), ('brief_initial_findings', 'brief_findings'),
        ('openai_fast_mode', 'openai_fast_mode'), ('timeout_seconds', 'request_timeout_seconds'))
        if getattr(args, argument, None) is not None}
    if overrides:
        settings = settings.model_copy(update=overrides)
        settings = LLMSettings.model_validate(settings.model_dump())
    ledger = None
    analysis_options = {}
    outline_name = getattr(args, 'report_outline', None)
    if outline_name:
        if not args.fresh:
            raise ValueError('--report-outline requires a fresh PDF run')
        from adaptive_document_agent.agent.guided import load_outline
        analysis_options['report_outline'] = load_outline(outline_name)
    if getattr(args, 'sponsored', False):
        from adaptive_document_agent.services.llm.sponsored import ledger_for
        from adaptive_document_agent.services.presentation_requirements import fixed_presentation_budget
        settings = sponsored_upload(settings, raw_pdf)
        ledger = ledger_for(settings)
        settings._local_receipts = []
        analysis_options['presentation_budget'] = fixed_presentation_budget()
    args.output.mkdir(parents=True, exist_ok=False)

    class DiagnosticGateway(LLMGateway):
        # This CLI has a guarded entry point. Only the parser receives the worker count.
        table_workers = getattr(args, "workers", None) or 1

        def record_validation_failure(self, record):
            super().record_validation_failure(record)
            with (args.output / 'validation_failures.jsonl').open('a', encoding='utf-8') as stream:
                print(json.dumps(record, ensure_ascii=False, default=str), file=stream)

        def _record(self, response, **kwargs):
            super()._record(response, **kwargs)
            if strict_cold and (response.usage is None or response.usage.cached_input_tokens != 0):
                raise RuntimeError('Strict cold start requires a confirmed zero cached input token count.')

        def generate_structured(self, messages, response_model, **kwargs):
            if staged:
                steps = summary.setdefault('decision_steps', [])
                check_staged_request(response_model.__name__, steps, replay, kwargs.get('allow_repair'))
                steps.append(response_model.__name__)
            if replay is not None:
                if response_model.__name__ != 'SemanticReview' or 'review_request_sha256' in summary:
                    raise ValueError('The offline replay permits one independent review only.')
                summary['review_request_sha256'] = verify_replay_request(
                    replay, source_hash, active_checkpoint, messages)
                save_summary()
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
            if outline_name and response_model.__name__ in {
                    'OutlineCoverageReview', 'OutlineSourceReview', 'OutlineDecisionReview',
                    'OutlineDraftCheck', 'OutlineRevisionCheck'}:
                # A stopped run may never produce analysis_data.json. Keep returned
                # findings for diagnosis only, never as reusable approvals or input.
                details = dict(operation=response_model.__name__, completed_calls=len(self.usage),
                               verdicts=[v.model_dump(mode='json') for v in value.verdicts])
                target = args.output / f'guided-review-{len(self.usage):03}-{uuid4().hex[:8]}.json'
                target.write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding='utf-8')
            if response_model.__name__ in {'DecisionFocus','DisclosureFocus','DecisionAgenda','DecisionDraft',
                                           'FittedCopy','DecisionReview','SemanticReview','ScopedRepair'}:
                record = dict(operation=response_model.__name__, source_sha256=source_hash,
                              proposal=value.model_dump(mode='json'))
                if response_model.__name__=='SemanticReview' and active_checkpoint:
                    record['parent']=active_checkpoint
                (args.output / f'{len(self.usage):03}-{response_model.__name__}.json').write_text(
                    json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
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
        mode='live_decision_edition' if decision_only else 'live_fresh_pdf' if args.fresh else 'live_reporting_resume',
        limit_seconds=gateway.run_deadline.limit_seconds,
        limit_includes_pptx_qa=bool(args.export_pptx),
        status='running', complete=False)
    if ledger is not None:
        summary.update(sponsored=True, committed_before_usd=ledger.report()['committed_usd'])
    if outline_name:
        summary['report_outline'] = outline_name
    summary_lock = Lock()

    def save_summary():
        with summary_lock:
            summary['elapsed_seconds'] = round(perf_counter() - started, 3)
            summary['llm_calls'] = len(gateway.usage)
            if ledger is not None:
                from collections import Counter
                summary.update(receipt_estimate(gateway.usage))
                (args.output / 'provider_receipts.json').write_text(
                    json.dumps(settings._local_receipts, indent=2), encoding='utf-8')
                summary['resolved_model_calls'] = dict(Counter(
                    u['resolved_model'] for u in gateway.usage if u.get('resolved_model') and not u.get('cache_hit')))
            summary['provider_cached_input_tokens'] = sum(u.get('cached_input_tokens') or 0 for u in gateway.usage)
            summary['missing_cache_metrics'] = sum(u.get('cached_input_tokens') is None for u in gateway.usage)
            (args.output / 'run_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
            (args.output / 'llm_usage.json').write_text(json.dumps(gateway.usage, ensure_ascii=False, indent=2), encoding='utf-8')

    def progress(stage):
        event = dict(elapsed_seconds=round(perf_counter() - started, 3), stage=stage,
                     llm_calls=len(gateway.usage))
        if ledger is not None:
            event.update(receipt_estimate(gateway.usage))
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
        if decision_only:
            from adaptive_document_agent.agent.decision_edition import prepare_decision_edition
            if source.decision_edition:
                raise ValueError('Checkpoint already has a decision edition. Use the original analysis.')
            result = source.model_copy(deep=True)
            from adaptive_document_agent.agent.decision_checkpoint import read_candidate, rejection_feedback
            candidate = read_candidate(seed_path, result) if seed_path else None
            feedback = rejection_feedback(seed_path, result) if seed_path else None
            summary['decision_seed_reused'] = candidate is not None
            summary['prior_critique_supplied'] = feedback is not None
            resume = json.loads(resume_path.read_bytes()) if resume_path else None
            agenda = json.loads(agenda_path.read_bytes()) if agenda_path else None
            if agenda is not None:
                summary.update(decision_agenda_resumed=True,agenda_checksum=agenda['checksum'],
                               decision_agenda=str(agenda_path))
            summary['decision_review_resumed'] = resume is not None
            def save_checkpoint(value):
                nonlocal active_checkpoint, replay
                active_checkpoint = value['checksum']
                (args.output / 'compiled.json').write_text(
                    json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
                if staged:
                    from scripts.replay_decisions import preview_for_review
                    progress('Checking the compiled draft offline before independent review')
                    replay = preview_for_review(source, raw_pdf, args)
            if resume is not None:
                if repair_path:
                    from adaptive_document_agent.agent.decision_disclosures import repair_major_findings
                    progress('Revising the cited major and minor findings together')
                    resume = repair_major_findings(gateway,result,resume,json.loads(repair_path.read_bytes()))
                save_checkpoint(resume)
            prepare_decision_edition(gateway, result, progress=progress, required=True,
                                     candidate=candidate, feedback=feedback, resume=resume,
                                     save_checkpoint=save_checkpoint,agenda=agenda)
        else:
            result = DocumentOrchestrator(gateway).analyse_pdf(raw_pdf,
                resume=None if args.fresh else source, progress=progress, **analysis_options)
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
        if ledger is not None:
            report = ledger.report()
            summary['committed_after_usd'] = report['committed_usd']
            summary['document_pending_usd'] = sum(
                item['committed_nusd'] for item in report['entries'] if item['state'] == 'pending') / 1_000_000_000
            (args.output / 'document_budget.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
        save_summary()
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--decision-resume', type=Path,
                        help='Revalidate an immutable compiled checkpoint and request only independent review.')
    parser.add_argument('--decision-replay', type=Path,
                        help='Match one review to the offline replay.json, including its prompt and schema.')
    parser.add_argument('--decision-repair', type=Path,
                        help='Request one bounded correction of all cited major and minor findings before review.')
    parser.add_argument('--decision-seed', type=Path,
                        help='Reuse evidence from a prior DecisionDraft for replanning with the same PDF.')
    parser.add_argument('--decision-agenda',type=Path,
                        help='Verify a saved preflight and resume with drafting, without repeating preflight.')
    parser.add_argument('--decision-only', action='store_true',
                        help='Use a completed analysis for one new reviewed edition. Stop at the first error.')
    parser.add_argument('--decision-staged', action='store_true',
                        help='Allow one preflight and draft, then require offline PPTX QA before one review.')
    parser.add_argument('--pdf', type=Path, required=True)
    parser.add_argument('--report-outline', help='Select a packaged research outline, e.g. investment-review')
    parser.add_argument('--simulation-receipt', type=Path,
                        help='Require an intact local rehearsal of the same guided build before any live call.')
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
    parser.add_argument('--sponsored', action='store_true',
                        help='Use the same Luna, Terra and Sol routing, PDF budget and slide limits as operator-funded uploads.')
    parser.add_argument('--render-node', type=Path)
    parser.add_argument('--render-module', type=Path)
    outcome = run(parser.parse_args())
    raise SystemExit(0 if outcome['complete'] else 1)
