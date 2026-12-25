"""Keep completed evidence and usage when the analysis spending budget expires."""
from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.services.analysis_deadline import AnalysisTimeLimitExceeded
from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION


def is_reporting_timeout(result):
    return (result is not None and result.failed_stage == 'analysis_time_limit'
            and result.retry_from == 'reporting'
            and result.failure_details.get('component') == 'AnalysisTimeLimit')


def retain_timed_out_result(state, gateway, deadline):
    error = AnalysisTimeLimitExceeded(deadline.limit_seconds)
    return _retain_partial(state, gateway, deadline, error, 'analysis_time_limit',
                           dict(component='AnalysisTimeLimit', limit_seconds=deadline.limit_seconds))


def retain_budget_stop(state, gateway, deadline, error):
    return _retain_partial(state, gateway, deadline, error, 'document_budget',
                           dict(component='DocumentBudget'))


def _retain_partial(state, gateway, deadline, error, stage, details):
    result = state.get('result')
    if result is None:
        raise error
    result.pipeline_version = PIPELINE_VERSION
    result.pipeline_state = 'partial'
    result.retry_from = 'reporting' if stage == 'analysis_time_limit' and state.get('reporting_ready') else None
    result.failed_stage = stage
    result.failure_details = dict(**details, error_type=type(error).__name__,
                                  message=str(error), stopped_stage=state.get('stage', ''))
    result.llm_usage = list(getattr(gateway, 'usage', []))
    result.pipeline_total_ms = round((deadline.clock() - deadline.started_at) * 1000)
    result.timings_ms.update(state.get('timings', {}))
    result.stage_details_ms.update(state.get('details', {}))
    recorded = {issue.model_dump_json() for issue in result.validation_warnings}
    for issue in state.get('issues', []):
        if issue.model_dump_json() not in recorded:
            result.validation_warnings.append(issue)
            recorded.add(issue.model_dump_json())
    result.validation_warnings.append(ValidationIssue(code=stage, stage='report',
        severity='warning', message=str(error)))
    return result
