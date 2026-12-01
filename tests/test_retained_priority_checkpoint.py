"""A saved priority response can supply draft copy, never its next review."""
import json

import pytest

from adaptive_document_agent.agent import retained_analysis as retained
from adaptive_document_agent.agent.retained_selection_feedback import retain_selection_feedback, selection_retry_feedback
from adaptive_document_agent.models import ValidationIssue
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_priority_patch import proposal


def checkpoint():
    result, first, draft, added = proposal()
    priorities = [first, 'additional']
    required = dict(accepted=False, missing_insight_ids=['additional'], prioritized_insight_ids=priorities,
                    reason='Include the material second finding.')
    patch = dict(reasons={'additional':added['reason']}, pages={'additional':added['page']})
    retained.select_retained_analysis(gateway([draft, required, patch, dict(accepted=True, reason='Complete.')]), result)
    index = next(i for i, issue in enumerate(result.validation_warnings) if issue.code == 'retained_page_draft_rejected')
    result.validation_warnings = result.validation_warnings[:index+1]
    result.validation_warnings.append(ValidationIssue(code='retained_selection_format_repair', stage='presentation',
        message=json.dumps(dict(attempt=2, status='failed', raw_response=json.dumps(dict(
            reasons=patch['reasons'], pages={}, additional=added['page'])), repair_response=json.dumps(patch)))))
    result.pipeline_state = 'partial'
    result.retry_from = 'reporting'
    result.failed_stage = 'presentation_selection'
    result.failure_details = dict(component='RetainedAnalysisSelection')
    return result, priorities


def test_reporting_retry_reuses_authored_pages_then_runs_new_coverage_review():
    result, priorities = checkpoint()
    result.validation_warnings.append(retain_selection_feedback(result))
    context = retained.selection_context(result, source_authoring=True)
    feedback = selection_retry_feedback(result, context)
    assert feedback['selection_unchanged'] and feedback['rejected_draft']['ordered_insight_ids'] == priorities
    assert not feedback['final_approval'] and not retained.selected_record(result)
    fresh = gateway([dict(accepted=True, reason='Fresh independent coverage.')])
    retained.select_retained_analysis(fresh, result)
    assert [entry['operation'] for entry in fresh.usage] == ['RetainedSelectionCoverage']
    assert retained.selected_record(result)['selection']['ordered_insight_ids'] == priorities


@pytest.mark.parametrize('drift', ['source', 'owner', 'priorities', 'response', 'fingerprint'])
def test_superseded_source_or_mismatched_patch_cannot_supply_replacement_pages(drift):
    result, _ = checkpoint()
    previous = result.validation_warnings
    if drift == 'source':
        result.document.pages[0].text += ' Changed evidence in the source packet.'
    elif drift == 'owner':
        record = json.loads(previous[-2].message)
        record['row_ids']['row-1'] = 'unrelated'
        previous[-2].message = json.dumps(record)
    elif drift == 'priorities':
        record = json.loads(previous[-2].message)
        record['reviewed_priorities'].reverse()
        previous[-2].message = json.dumps(record)
    elif drift == 'fingerprint':
        record = json.loads(previous[-3].message)
        record['input_fingerprint'] = 'stale'
        previous[-3].message = json.dumps(record)
    else:
        record = json.loads(previous[-1].message)
        repair = json.loads(record['repair_response'])
        repair['pages']['additional']['message'] = 'Changed after initial authorship.'
        record['repair_response'] = json.dumps(repair)
        previous[-1].message = json.dumps(record)
    issue = retain_selection_feedback(result)
    assert issue is not None and 'recovered_priority_patch' not in json.loads(issue.message)


def test_old_hash_accepts_only_reordering_complete_scoped_calculation_blocks():
    from adaptive_document_agent.agent.retained_priority_checkpoint import _legacy_calculation_order_matches
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog, scoped_calculation_catalog
    from tests.test_scoped_presentation_calculations import conflicting_tables

    result, _, primary = conflicting_tables()
    alternative = result.observations[len(primary):]
    scopes = [[o.id for o in rows] for rows in (primary, alternative)]
    blocks = [list(calculation_catalog(rows).values()) for rows in (primary, alternative)]
    assert all(len(block) >= 2 for block in blocks)
    fresh = list(scoped_calculation_catalog(result.observations, scopes).values())
    assert fresh == list(scoped_calculation_catalog(result.observations, reversed(scopes)).values())
    legacy = [*blocks[1], *blocks[0]]
    payload = dict(bound_calculations=fresh, planned_source_citations=[dict(observation_ids=ids) for ids in scopes])
    expected = retained.fingerprint(dict(payload, bound_calculations=legacy))
    assert _legacy_calculation_order_matches(payload, result, expected)
    legacy[0], legacy[1] = legacy[1], legacy[0]
    assert not _legacy_calculation_order_matches(payload, result,
        retained.fingerprint(dict(payload, bound_calculations=legacy)))
    assert not _legacy_calculation_order_matches(dict(payload, source_rows=['changed']), result, expected)
