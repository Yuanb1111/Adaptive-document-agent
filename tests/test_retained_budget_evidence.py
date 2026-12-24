"""Physical page removal keeps the original audit and selects owner-indexed evidence together."""
from copy import deepcopy
import json

import pytest

from adaptive_document_agent.agent import retained_analysis as retained
from adaptive_document_agent.agent.retained_budget_refinement import (
    project_retained_budget, RetainedPhysicalBudgetSelection,
)
from adaptive_document_agent.models import PipelineResult
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_budget_refinement import prepared, proposal


def stored(result):
    return next(w for w in reversed(result.validation_warnings) if w.code == retained.SELECTION_CODE)


@pytest.mark.parametrize("first", [True, False])
def test_projection_keeps_exact_evidence_by_owner_including_sparse_maps(first):
    result = prepared()
    record = retained.selected_record(result)
    a, b = record["selection"]["ordered_insight_ids"]
    keep, drop = (a, b) if first else (b, a)
    indexes = dict(fact_bindings={a: {"passages":["p4.1"]}, b: {"passages":["p5.1"]}},
                   driver_periods={a: ["FY2015"], b: ["FY2016"]},
                   repeated_display_evidence={a: [{"period":"FY2015"}]},
                   approved_chart_ids={b:"chartB"},
                   review_source_notes={a:[{"page":4}], b:[{"page":5}]})
    stored(result).message = json.dumps(dict(record, **indexes, final_presentation_approval=True))
    original = result.model_dump_json()
    decisions = RetainedPhysicalBudgetSelection.model_validate(proposal(result))
    decisions.decisions.reverse()
    for choice in decisions.decisions:
        choice.include = choice.insight_id == keep
    candidate = project_retained_budget(result, decisions, {"analysis":2})
    assert result.model_dump_json() == original
    active = retained.selected_record(PipelineResult.model_validate_json(candidate.model_dump_json()))
    for name, index in indexes.items():
        assert active[name] == ({keep:index[keep]} if keep in index else {})
    assert active["selection"]["ordered_insight_ids"] == [keep]
    assert active["physical_budget"]["original_order"] == [a, b]
    assert not active["final_presentation_approval"]
    assert [d["insight_id"] for d in active["selection"]["decisions"] if d["decision"]=="omit"] == [drop]
    history = [w.message for w in candidate.validation_warnings if w.code == retained.SELECTION_CODE]
    assert history[-2] == stored(result).message
    assert candidate.analysis_results == result.analysis_results and candidate.observations == result.observations
    assert candidate.charts == result.charts and candidate.document == result.document


@pytest.mark.parametrize("detached", [False, True])
def test_projection_cannot_heal_an_invalid_source_record_by_omitting_a_page(detached):
    from tests.test_retained_source_citations import fixture
    result, _, selection = fixture()
    owner = selection.ordered_insight_ids[0]
    retained.select_retained_analysis(
        gateway([
            selection.model_dump(),dict(accepted=True,reason="Review this source.")]),result)
    record = retained.selected_record(result)
    bindings = {owner:{}, "stale":{}} if detached else {}
    stored(result).message = json.dumps(dict(record, fact_protocol=2, fact_bindings=bindings))
    original = deepcopy(result)
    with pytest.raises(ValueError, match="Missing or detached retained page facts"):
        project_retained_budget(result, RetainedPhysicalBudgetSelection.model_validate(proposal(result)), {})
    assert original == result
