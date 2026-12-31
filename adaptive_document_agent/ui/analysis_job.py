"""A session-owned analysis worker. No Streamlit calls run on this thread."""

import logging
from threading import RLock, Thread
from uuid import uuid4

from adaptive_document_agent.services.pipeline_completion import is_complete
from .processing_progress import ProcessingProgress
from adaptive_document_agent.services.analysis_deadline import AnalysisDeadline, AnalysisTimeLimitExceeded

_LOGGER = logging.getLogger('adaptive_document_agent.timing.analysis_attempt')


def new_attempt():
    progress = ProcessingProgress(None)
    progress.update('Starting analysis')
    return {'id': uuid4().hex, 'state': 'running', 'stage': 'Starting analysis',
            'lock': RLock(), 'progress': progress, 'published': False,
            'deadline': AnalysisDeadline(started_at=progress.started_at)}


def snapshot(attempt):
    with attempt['lock']:
        if attempt['state'] == 'running' and not attempt['deadline'].remaining:
            attempt['progress'].fail(f"{attempt['deadline'].limit_label} limit reached; stopping, no new model requests")
            attempt['progress'].stopped_at = attempt['deadline'].expires_at
        return {**attempt, 'progress': attempt['progress'].snapshot()}


def start_worker(target):
    worker = Thread(target=target, name='document-analysis', daemon=True)
    worker.start()
    return worker


def execute(attempt, *, gateway_factory, orchestrator_factory, raw_pdf, scope_key,
            scope, analysis_focus, cache, resume, presentation_budget, scope_usage, report_outline=None):
    """Publish terminal state last, after result/usage metadata are available."""
    gateway = None
    _LOGGER.info('Analysis attempt %s started', attempt['id'])

    def update(stage):
        attempt['deadline'].check()
        with attempt['lock']:
            attempt['stage'] = stage
            attempt['progress'].update(stage)
        _LOGGER.info('Analysis attempt %s stage: %s', attempt['id'], stage)

    try:
        gateway = gateway_factory()
        gateway.run_deadline = attempt['deadline']
        attempt['deadline'].check()
        gateway.usage.extend(scope_usage)
        result = orchestrator_factory(gateway, cache=cache).analyse_pdf(
            raw_pdf, progress=update, analysis_focus=analysis_focus, scope=scope,
            **({'report_outline': report_outline} if report_outline is not None else {}),
            **({'resume': resume} if resume is not None else {}),
            **({'presentation_budget': presentation_budget} if presentation_budget is not None else {}))
        if not attempt['deadline'].remaining and result.failed_stage != 'analysis_time_limit':
            from adaptive_document_agent.agent.analysis_time_limit import retain_timed_out_result
            result = retain_timed_out_result({'result': result, 'stage': attempt['stage'],
                'reporting_ready': is_complete(result) or result.retry_from == 'reporting'},
                gateway, attempt['deadline'])
        with attempt['lock']:
            attempt['result'] = result
            if is_complete(result):
                attempt['progress'].update('Complete')
                attempt['state'] = 'complete'
            else:
                if getattr(getattr(gateway, 'settings', None), 'presentation_strategy', None) == 'full_catalog':
                    result.failure_details['retry_strategy'] = 'full_catalog'
                stage = result.failed_stage.replace('_', ' ') if result.failed_stage else attempt['stage']
                reason = result.failure_details.get('message')
                detail = ' '.join(reason.split())[:1400] if isinstance(reason, str) else ''
                message = f'Analysis stopped during {stage}.'
                if detail:
                    message += f' {detail.rstrip(".")}.'
                if report_outline is None:
                    message += ' Retry to continue from retained evidence.'
                else:
                    message += ' Retrying a research outline starts a new analysis.'
                attempt['failure'] = {
                    'scope_key': scope_key, 'scope': scope,
                    'message': (detail if result.failed_stage == 'document_budget' else
                        str(AnalysisTimeLimitExceeded(attempt['deadline'].limit_seconds)) if result.failed_stage == 'analysis_time_limit' else
                        message),
                    'usage': list(gateway.usage)}
                message = stage if stage.startswith('Analysis incomplete') else 'Analysis incomplete: ' + stage
                attempt['progress'].fail(f"{attempt['deadline'].limit_label} analysis limit reached" if result.failed_stage == 'analysis_time_limit'
                                         else message)
                attempt['state'] = 'partial'
    except BaseException as exc:
        interrupted = not isinstance(exc, Exception)
        with attempt['lock']:
            attempt['failure'] = {
                'scope_key': scope_key, 'scope': scope,
                'message': ('Analysis was interrupted. Retry to start a new analysis.' if interrupted and report_outline is not None
                            else 'Analysis was interrupted. Retry to reuse successful cached work.' if interrupted
                            else f'Analysis could not be completed: {exc}'),
                'usage': list(getattr(gateway, 'usage', None) or scope_usage)}
            diagnostics = getattr(exc, 'diagnostics', None)
            if isinstance(diagnostics, dict):
                attempt['failure']['diagnostics'] = diagnostics
            attempt['progress'].fail('Analysis stopped: ' + attempt['stage'])
            attempt['state'] = 'interrupted' if interrupted else 'failed'
    _LOGGER.info('Analysis attempt %s %s at %s', attempt['id'], attempt['state'], attempt['stage'])
