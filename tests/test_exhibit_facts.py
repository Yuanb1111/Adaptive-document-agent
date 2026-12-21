"""The same word can have different evidence requirements on a single page."""
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_driver_periods import CONTEXT, driver_periods
from adaptive_document_agent.agent.chart_interpretation import ChartInterpretation
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.retained_page_sources import BoundAuthoredContext
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.services.claim_facts import Fact, Role, validation_view
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from adaptive_document_agent.validation.decision_purpose import objective_facts
from adaptive_document_agent.validation.presentation_direction_evidence import validate_displayed_claims
from tests.test_chart_driver_periods import point
from tests.test_topic_coverage_review import _observation


def fixture():
    rows = [point("FY2020", id="x1"), point("FY2021", id="x2"),
            point("FY2020", id="y1", metric_original="Visits"),
            point("FY2021", id="y2", metric_original="Visits")]
    result = NS(document=NS(pages=[]), observations=rows)
    evidence = {}
    choices = driver_periods(result, ["x1", "x2"], ["y1", "y2"], evidence=evidence)
    source = ExhibitPassages([
        dict(page=2, text="Program costs include staff training."),
        dict(page=7, text="Members may enrol after the six-week trial period ended."),
        dict(page=9, text="The program reached more members through referrals.")])
    item = ChartInterpretation(finding="x", judgment="Test whether staffing supports outreach and expansion.",
        qualification="Staff costs alone cannot establish effectiveness.", passages=["p2.1"],
        drivers=[dict(scope=CONTEXT, description="describes access after the six-week trial ended.",
                      passages=["p7.1"]),
                 dict(scope="FY2020 to FY2021", description="attributes participation to referrals.",
                      passages=["p9.1"])])
    return item, source, choices, evidence


def test_compiler_preserves_semantic_roles_and_distinct_cell_pairs():
    item, source, choices, evidence = fixture()
    before = item.model_dump()
    bound = compile_exhibit(item, source, choices, evidence)
    assert item.model_dump() == before
    assert bound.narrative == item.judgment + " " + item.qualification
    assert (bound.decision.role, bound.limitation.role) == (Role.DECISION, Role.LIMITATION)
    assert [f.text for f in bound.objectives] == ["expansion"]
    assert [e.page for e in bound.decision.evidence] == [2]
    assert bound.conditions[0][0].evidence[0].page == 7 and not bound.conditions[1]
    assert bound.explanations[0].scope == CONTEXT
    assert bound.explanations[1].evidence[0].page == 9
    comparisons = bound.record()["periods"]["FY2020 to FY2021"]
    assert [f["rows"] for f in comparisons] == [("x1", "x2"), ("y1", "y2")]
    assert all(f["role"] == "comparison" for f in comparisons)
    assert all(e.text == source.pages[e.page][e.start:e.end]
               for fact in bound.explanations for e in fact.evidence)


def test_unsupported_condition_cannot_borrow_another_drivers_evidence():
    item, source, choices, evidence = fixture()
    item.drivers[0].passages = ["p9.1"]
    item.drivers[1].passages = ["p7.1"]
    bound = compile_exhibit(item, source, choices, evidence)
    assert bound.conditions == ((), ())
    from adaptive_document_agent.agent.reported_source_context import (
        qualified_source_statement, reported_source_components)
    first = bound.drivers[0]
    statement = qualified_source_statement(first)
    _, accepted = reported_source_components(bound.narrative + " " + statement,
        [driver.quote for driver in bound.drivers], declared=[first])
    assert not accepted


def test_no_authority_from_unbound_labels_or_a_stale_view():
    item, source, choices, evidence = fixture()
    evidence.pop("FY2020 to FY2021")
    with pytest.raises(ValueError, match="evidence"):
        compile_exhibit(item, source, choices, evidence)
    fact, = objective_facts(item.judgment)
    with pytest.raises(ValueError):
        validation_view(" " + item.judgment, (fact,), Role.OBJECTIVE)
    with pytest.raises(ValueError):
        validation_view("22", (Fact(Role.OBSERVATION, 0, 2, "22"),), Role.OBSERVATION)


@pytest.mark.parametrize("action", ["supports", "enables", "can facilitate", "would finance"])
def test_retained_decision_and_duplicate_bullet_preserve_the_independent_qualification(action):
    judgment = f"Assess whether capacity {action} recruitment and expansion."
    message = judgment + " Available hours showed expansion."
    rows = [_observation("Available hours", "FY2020", 400), _observation("Available hours", "FY2021", 120)]
    slide = PresentationSlide(id="slide", title="Available hours", slide_type="analysis",
                              message=message, bullets=[message], observation_ids=[o.id for o in rows])
    context = {slide.id: BoundAuthoredContext(message, [], [], judgment)}
    issues = validate_displayed_claims(ClaimValidator(), slide, rows, NS(slides=[slide]), {},
                                       checked_context=context)
    assert {e.target_component for e in issues} == {"message", "bullet"}
    assert len(issues) == 2
    assert all(e.claim_start == message.rindex("expansion") for e in issues)


@pytest.mark.parametrize("claim", [
    "Determine whether the team reported expansion.",
    "Assess whether staffing supports expansion from 2022 to 2024.",
    "Consider whether staffing supports expansion of 30 percent.",
    "Test whether capacity can fund revenue growth.",
    "Test whether recorded growth can continue.",
    "The program reported an improvement in participation.",
    "Check whether staffing supports expansion in production.",
    "Check whether staffing supports growth by five percent.",
])
def test_decision_field_cannot_exempt_observed_or_quantified_results(claim):
    assert not objective_facts(claim)
