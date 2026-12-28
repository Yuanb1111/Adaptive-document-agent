"""Resume validated upstream work after a retained briefing or integration failure."""
import json

from adaptive_document_agent.extraction.source_header_scope import source_header_issues
from adaptive_document_agent.services.company_summary import require_verified_introduction
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
from adaptive_document_agent.validation.report_validator import ReportValidator

from .analysis_time_limit import is_reporting_timeout
from .company_introduction import _has_valid_introduction
from .report_generator import ReportGenerator
from .retained_analysis import (
    SELECTION_CODE, RetainedAnalysisSelection, _validate_selection, can_reuse, fingerprint,
    selected_record, selection_context, selection_input_matches,
)


def _final_source_retry(previous):
    """Keep a draft whose selection was accepted, but grant no source verdict.

    A renderer/validator correction must not force the writer to replace every
    previously bound page. The normal publication gate reviews the whole draft
    again; content still rejected by that gate remains a failed attempt.
    """
    if (previous is None or previous.failed_stage != 'presentation_coverage'
            or previous.failure_details.get('component') != 'PresentationCoverage'):
        return False
    from .retained_selection_feedback import can_retry_source_review
    if can_retry_source_review(previous):
        # A fresh rejection must reach the existing bounded page-correction
        # route. Reusing its unchanged plan would repeat the same failure.
        return False
    from .retained_analysis_review import RetainedAnalysisReview, REVIEW_CODE
    latest = next((w for w in reversed(previous.validation_warnings) if w.code == REVIEW_CODE), None)
    if latest is None and previous.failure_details.get('error_type') == 'LLMStructuredOutputError':
        # A capped review never produced a verdict. Recover only an eligible
        # draft and run the entire review again after the normal input checks.
        last = previous.llm_usage[-1] if previous.llm_usage else {}
        return (last.get('stage') == 'presentation' and last.get('operation') == 'RetainedAnalysisReview'
                and last.get('status') == 'truncated' and last.get('finish_reason') == 'length')
    try:
        record = json.loads(latest.message)
        review = RetainedAnalysisReview.model_validate(record['review'])
        ids = {s.id for s in previous.presentation_plan.slides if s.slide_type == 'analysis'}
        return (record['contract'] == 1 and review.omissions_accepted and bool(ids)
                and len(review.verdicts) == len(ids) and {v.slide_id for v in review.verdicts} == ids)
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def retained_brief_reporting(previous, current, gateway, requested_focus=None, scope=None):
    """Return only the stages whose saved bindings still match current inputs."""
    timed_out = is_reporting_timeout(previous)
    budget_retry = (previous is not None and previous.failed_stage == 'presentation_budget'
                    and previous.failure_details.get('component') == 'PresentationBudget')
    from .retained_selection_feedback import can_retry_source_review
    source_copy_retry = previous is not None and can_retry_source_review(previous)
    final_retry = not source_copy_retry and _final_source_retry(previous)
    if source_copy_retry:
        from .retained_analysis_review import RetainedAnalysisReview, REVIEW_CODE
        review = json.loads(next(w.message for w in reversed(previous.validation_warnings)
                                 if w.code == REVIEW_CODE))
        verdict = RetainedAnalysisReview.model_validate(review.get('effective_review', review['review']))
        if not verdict.omissions_accepted:
            from .retained_omission_repair import reserve_drafts
            from .omitted_exhibit import named_exhibits
            context = selection_context(previous)
            source_copy_retry = bool(reserve_drafts(previous, context) or
                named_exhibits(previous, context, selected_record(previous), verdict))
    if (previous is None or previous.pipeline_state != 'partial' or previous.retry_from != 'reporting'
            or ((previous.failed_stage, previous.failure_details.get('component')) not in
                {('executive_brief', 'ExecutiveBrief'), ('source_integration', 'SourceIntegration')}
                and not source_copy_retry and not budget_retry and not timed_out and not final_retry)
            or previous.presentation_topics is not None or not previous.presentation_plan
            or not previous.report_plan or not previous.charts or not previous.report_markdown
            or not previous.insights or not any(w.code == SELECTION_CODE for w in previous.validation_warnings)
            or getattr(getattr(gateway, 'settings', None), 'presentation_strategy', None) != 'retained_analysis'):
        return None
    if requested_focus is not None and requested_focus.strip() != (previous.profile.analysis_focus or '').strip():
        return None
    if scope is not None and [(p.start_page, p.end_page) for p in scope.page_ranges] != previous.profile.analysis_page_ranges:
        return None
    if any(getattr(current, key) != getattr(previous, key) for key in
           ('document', 'profile', 'observations', 'analysis_plan', 'analysis_results')):
        return None
    candidate = current.model_copy(update={
        'insights': [i.model_copy(deep=True) for i in previous.insights],
        'report_plan': previous.report_plan.model_copy(deep=True),
        'charts': [c.model_copy(deep=True) for c in previous.charts],
        'presentation_plan': previous.presentation_plan.model_copy(deep=True),
        'validation_warnings': [*current.validation_warnings,
                                *(w.model_copy(deep=True) for w in previous.validation_warnings
                                  if w.code in {'retained_selection_coverage', 'chart_revision_candidate', SELECTION_CODE})],
    })
    if budget_retry or source_copy_retry or final_retry:
        candidate.validation_warnings.extend(w.model_copy(deep=True) for w in previous.validation_warnings
            if w.code in {'source_integration_review', 'source_integration_unresolved',
                          'executive_brief_review_checkpoint', 'report_audit_scope_review'})
    try:
        record = selected_record(candidate)
        context = selection_context(candidate)
        if not can_reuse(gateway, previous) or record['contract'] != 1 or not selection_input_matches(record, context, candidate):
            return None
        selection = RetainedAnalysisSelection.model_validate(record['selection'])
        _validate_selection(selection, context)
        if record.get('chart_interpretation'):
            from .reported_period_exhibit import needs_period_exhibit_refresh
            if needs_period_exhibit_refresh(candidate, selection, context['source_rows']):
                return None  # Recompile the native exhibit and review its new evidence fingerprint.
        slides = [slide for slide in candidate.presentation_plan.slides if slide.slide_type == 'analysis']
        if [slide.insight_ids for slide in slides] != [[key] for key in selection.ordered_insight_ids]:
            return None
        if not _has_valid_introduction(candidate.presentation_plan, candidate):
            return None
        require_verified_introduction(candidate)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    if timed_out and record.get('source_authoring'):
        from .retained_page_sources import AuthoredPageErrors, validate_authored_pages
        try:
            validate_authored_pages(selection, context, candidate)
        except AuthoredPageErrors as errors:
            from .retained_timeout_copy import repair_timeout_copy
            from adaptive_document_agent.services.llm.exceptions import LLMResponseError
            try:
                repair_timeout_copy(gateway, candidate, selection, context, errors)
            except (ValueError, LLMResponseError) as exc:
                candidate.pipeline_state, candidate.retry_from = 'partial', 'reporting'
                candidate.failed_stage = 'presentation_selection'
                candidate.failure_details = dict(component='RetainedAnalysisSelection',
                    error_type=type(exc).__name__, message=str(exc))
                return candidate
        except ValueError:
            return None
    if timed_out and record.get('chart_interpretation'):
        from .chart_publication import reader_driver_windows
        pages = {d.insight_id: d.page for d in selection.decisions if d.page}
        for slide in slides:
            page = pages.get(slide.insight_ids[0])
            if page and slide.bullets:
                rows = [o for o in candidate.observations if o.id in slide.observation_ids]
                slide.bullets[1:] = reader_driver_windows(slide.bullets[1:], page.source_context, rows, candidate)
    try:
        PresentationPlanValidator().validate(candidate.presentation_plan, candidate)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    for warning in source_header_issues(candidate.document):
        if warning not in candidate.validation_warnings:
            candidate.validation_warnings.append(warning)
    candidate.report_markdown = ReportGenerator().generate(candidate.profile, candidate.report_plan,
        candidate.insights, candidate.validation_warnings, observations=candidate.observations,
        charts=candidate.charts)
    candidate.validation_warnings.extend(
        ReportValidator().validate(candidate.report_markdown, candidate.analysis_results).issues)
    if budget_retry or source_copy_retry or final_retry:
        candidate.executive_brief = checked_published_brief(previous, candidate)
        if budget_retry and candidate.executive_brief is None:
            # A deferred brief can encounter overflow before integration. Only
            # its exact pre-integration checkpoint is eligible for that stage.
            candidate.executive_brief = checked_integration_input(previous, candidate)
        if candidate.executive_brief is None and not final_retry:
            if not (budget_retry and _unchanged_brief_draft(previous)):
                return None
            # Native preparation may have changed the review environment.
            # Reuse the validated plan only and generate a fresh briefing.
        if source_copy_retry or final_retry:
            # The saved objection belongs to the original review. Rebuild the
            # labels on the candidate only, before measuring and reviewing it.
            from .chart_planner import ChartPlanner
            by_id = {o.id: o for o in candidate.observations}
            candidate.charts = [ChartPlanner.refresh_period_labels(c, by_id) for c in candidate.charts]
        if source_copy_retry:
            from .retained_source_retry import repair_retained_source_copy, restore_reviewed_copy
            from adaptive_document_agent.services.llm.exceptions import LLMResponseError
            try:
                if verdict.omissions_accepted:
                    # The rebuilt shell has no native pagination trace. Measure its
                    # actual slides before the writer applies single-page copy limits.
                    from .presentation_budget_refinement import measure
                    measure(candidate)
                    from .retained_analysis_review import REVIEW_CODE, can_focus_chart_wording
                    try:
                        restored = restore_reviewed_copy(candidate, verdict)
                    except ValueError:
                        restored = False
                    if restored:
                        # No acceptance transfers to the revised plan. The
                        # normal budget, source review and export gates follow.
                        return candidate
                    if (sum(w.code == REVIEW_CODE for w in previous.validation_warnings) > 1
                            and (previous.failure_details.get('error_type') == 'AuthoredPageErrors'
                                 or previous.failure_details.get('message', '').startswith('Retained-analysis evidence review rejected'))
                            and can_focus_chart_wording(candidate, verdict)):
                        focused = candidate.model_copy(deep=True)
                        try:
                            repair_retained_source_copy(gateway, focused, previous, driver_wording_only=True)
                        except ValueError:
                            repair_retained_source_copy(gateway, candidate, previous)
                        else:
                            candidate = focused
                    else:
                        repair_retained_source_copy(gateway, candidate, previous)
                else:
                    from .retained_omission_repair import repair_retained_omission
                    if not repair_retained_omission(gateway, candidate, verdict):
                        raise ValueError('The rejected omission has no reusable source-authored draft.')
            except (LLMResponseError, ValueError) as exc:
                # Keep the last complete source-bound shell when the bounded
                # local edit fails. A partially merged selection is not a new
                # publication checkpoint and cannot inherit any approval.
                failed = previous.model_copy(deep=True)
                draft = next((w for w in reversed(candidate.validation_warnings)
                              if w.code == 'chart_revision_candidate'), None)
                if draft is not None and draft not in failed.validation_warnings:
                    failed.validation_warnings.append(draft)
                failed.failure_details = {**failed.failure_details,
                    'message': f'Retained publication-copy correction failed: {exc}'}
                return failed
    elif previous.failed_stage == 'source_integration' or timed_out:
        candidate.executive_brief = checked_integration_input(previous, candidate)
    return candidate


def _unchanged_brief_draft(previous):
    """Identify the last saved draft without granting it any review status."""
    last = next((w for w in reversed(previous.validation_warnings)
                 if w.code == 'executive_brief_review_checkpoint'), None)
    if last is None or previous.executive_brief is None:
        return False
    try:
        return json.loads(last.message)['candidate'] == previous.executive_brief.model_dump(mode='json')
    except (ValueError, KeyError, TypeError):
        return False


def _unlinked_chart_replacement(previous, current, brief, record, replacement):
    """Recognize one new native chart outside an otherwise unchanged published brief.

    The new page still needs an independent publication review. Its old chart
    remains in the catalog for provenance, so comparing lengths alone would
    discard the review of every unrelated briefing item.
    """
    from .chart_interpretation import native_exhibits

    if (not replacement or record.get('fact_protocol') != 2
            or len(current.charts) != len(previous.charts) + 1
            or current.charts[:-1] != previous.charts):
        return False
    incoming, outgoing = replacement['include_id'], replacement['omit_id']
    added = current.charts[-1]
    if (added.id in {c.id for c in previous.charts}
            or record['approved_chart_ids'].get(incoming) != added.id):
        return False
    before, after = previous.presentation_plan.slides, current.presentation_plan.slides
    if len(before) != len(after):
        return False
    changed = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
    if len(changed) != 1:
        return False
    old, new = changed[0]
    if (old.id != new.id or old.slide_type != 'analysis' or new.slide_type != 'analysis'
            or old.insight_ids != [outgoing] or new.insight_ids != [incoming]
            or new.chart_ids != [added.id] or any(new.id in i.analysis_slide_ids for i in brief.items)
            or any(added.id in s.chart_ids for s in after if s is not new)):
        return False
    return native_exhibits(current, selection_context(current)).get(incoming) == added


def checked_published_brief(previous, current):
    """Reuse identical source-complete published copy, never a failed draft verdict."""
    from adaptive_document_agent.services.pipeline_completion import source_review_complete
    from adaptive_document_agent.services.executive_brief import validate_executive_brief
    from .source_integration_review import _fingerprint
    from .closing_comparison import same_chart_inputs
    if previous is not None and not (previous.profile.source_coverage
            and previous.profile.source_coverage.checks_by_review_id()):
        return checked_integration_input(previous, current)
    brief = previous.executive_brief if previous is not None else None
    if (brief is None or not source_review_complete(previous)
            or current.executive_brief is not None and current.executive_brief != brief
            or current.presentation_plan is None or previous.presentation_plan is None
            or current.presentation_plan.company != previous.presentation_plan.company
            or [s for s in current.presentation_plan.slides if s.slide_type != 'analysis']
                != [s for s in previous.presentation_plan.slides if s.slide_type != 'analysis']
            or any(getattr(previous, key) != getattr(current, key) for key in
                   ('document', 'observations', 'analysis_plan', 'analysis_results', 'insights', 'report_plan'))):
        return None
    try:
        record = selected_record(current)
        old_order = selected_record(previous)['selection']['ordered_insight_ids']
        new_order = record['selection']['ordered_insight_ids'] if record else []
        replacement = (record or {}).get('physical_budget', {}).get('omission_replacement')
        same_audience = old_order == new_order
        from .linked_decision_brief import linked_exhibits_match
        if not linked_exhibits_match(brief,previous.presentation_plan,current.presentation_plan):
            return None
        replaced = (replacement and replacement['omit_id'] in old_order and replacement['include_id'] not in old_order
                    and new_order == [replacement['include_id'] if iid == replacement['omit_id'] else iid
                                      for iid in old_order])
        if not same_chart_inputs(previous, current) and not (replaced and
                _unlinked_chart_replacement(previous, current, brief, record, replacement)):
            return None
        if (not record or not selection_input_matches(record, selection_context(current), current)
                or not (same_audience or replaced)
                or _fingerprint(previous, brief) != _fingerprint(current, brief)
                or validate_executive_brief(brief, current)):
            return None
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    return brief.model_copy(deep=True)


def checked_integration_input(previous, current):
    """Recognize only the latest completed review of this exact pre-integration input."""
    from adaptive_document_agent.services.executive_brief import validate_executive_brief
    from .brief_item_repair import topic_coverage_errors
    from .brief_review_checkpoint import checkpoint_context_matches

    brief = previous.executive_brief
    last = next((w for w in reversed(previous.validation_warnings)
                 if w.code == 'executive_brief_review_checkpoint'), None)
    if (brief is None or last is None or not brief.title.strip()
            or current.executive_brief is not None and current.executive_brief != brief):
        return None
    try:
        record = json.loads(last.message)
        context = record['source_context']
        if (record['semantic_approval'] is not True or record['pending'] != [] or record['unavailable'] != {}
                or record['checked'] != {str(i): [] for i in range(len(brief.items))}
                or record['candidate'] != brief.model_dump(mode='json')
                or not checkpoint_context_matches(record, brief, current)):
            return None
        topics = [(topic['title'], topic['pages']) for topic in context['selected_analysis_topics']]
        if (len(brief.items) > context['output_limits']['maximum_findings']
                or validate_executive_brief(brief, current) or topic_coverage_errors(brief, topics)):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return brief.model_copy(deep=True)
