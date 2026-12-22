"""A timed activity must be provable before any exhibit wording is requested."""
from copy import deepcopy
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_author import planned_exhibits
from adaptive_document_agent.agent.exhibit_facts import period_facts
from adaptive_document_agent.agent.exhibit_plan import GeneratedExhibitPlan, validate_plan
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from adaptive_document_agent.services.llm.gateway import LLMGateway
from tests.test_change_series import FLOW
from tests.test_exhibit_causality import whole
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_graph import branch
from tests.test_exhibit_plan import scoped, submit


ACTIVITY = "additional fundraising during the third quarter"
PROOF = "Project grants increased from FY2018 to FY2020 due to " + ACTIVITY + "."


def case(text=PROOF, **changes):
    _, catalog, evidence, plan, copy = whole()
    source = ExhibitPassages([dict(page=1, text=text + "\n\nAppeals ran in the first half.")])
    event = dict(kind="operating_cause", passage="p1.1", source_subject="Project grants",
                 display_subject="Project grants", source_activity=ACTIVITY, timing="third quarter")
    event.update(changes)
    plan["drivers"][0].update(movement=None, relation=event)
    return scoped((source, catalog, evidence, plan, copy))


def verify(inputs):
    source, catalog, evidence, plan, _ = inputs
    options = catalog["driver_periods"]
    return validate_plan(GeneratedExhibitPlan.model_validate(plan), source, options,
                         period_facts(options, evidence.endpoints["a"]), evidence.observations, [])


def test_operating_window_survives_pdf_line_break_with_no_change_to_the_input():
    inputs = case(PROOF.replace("fundraising during", "fundraising\nduring"))
    original = deepcopy(inputs[3])
    assert verify(inputs).periods[0].label == "FY2018 to FY2020"
    inputs[4]["driver_1"] = dict(activity=ACTIVITY, wording=dict(
        body="Project grants rose due to " + ACTIVITY + ".", mention="Project grants", link="name"))
    _, facts = submit(inputs, native=True)
    event = facts.explanations[0].operating
    assert event.source_activity.text == ACTIVITY.replace("fundraising ", "fundraising\n")
    for part in (event.source_subject, event.source_activity, event.source_time, event.sentence):
        assert inputs[0].pages[part.page][part.start:part.end] == part.text
    assert inputs[3] == original


@pytest.mark.parametrize("field,value", [
    ("timing", "first half"), ("source_activity", "other activity"), ("source_subject", "Other grants"),
])
def test_unowned_literal_blocks_wording_and_identifies_the_field_without_relocating_it(field, value):
    source, catalog, evidence, plan, _ = case(**{field: value})
    # Citing another passage too cannot transfer an activity window from it.
    plan["drivers"][0]["passages"].append("p1.2")
    original = deepcopy(plan)
    gateway = strict_gateway(dict(a=plan))
    with patch.object(LLMGateway, "replays_responses", False), pytest.raises(LLMResponseError):
        planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                         dict(findings={"a": catalog}), (), ())
    failure, = gateway.validation_failure["failures"]
    assert len(gateway.client.calls) == 1
    assert f"drivers[0]: relation.{field}" in failure["problems"]
    assert "p1.1" in failure["problems"]
    assert failure["submitted"] == dict(plan=original, wording=None)


@pytest.mark.parametrize("text,changes,message", [
    (PROOF, dict(timing="FY2020"), "half or quarter"),
    (PROOF, dict(timing="the third quarter"), "half or quarter"),
    (PROOF, dict(source_activity="additional fundraising"), "source_activity"),
    (PROOF.replace("FY2020", "FY2019"), {}, "sentence"),
    (PROOF.replace("due to", ". Donations rose due to"), {}, "sentence"),
    (PROOF + " " + PROOF, {}, "sentence"),
    (PROOF, dict(display_subject="Rental receipts"), "series"),
    (PROOF, dict(passage="p1.2"), "relation.passage"),
])
def test_no_date_substitution_or_cross_sentence_binding(text, changes, message):
    with pytest.raises(ValueError, match=message):
        verify(case(text, **changes))


def test_dated_cause_uses_its_explicit_attribution_without_promoting_context():
    event = FLOW.split(", mainly due to")[0]
    proof = event + ", consistent with seasonal patterns, and was attributable to local donations."
    inputs = whole(proof)
    movement = inputs[3]["drivers"][0]["movement"]
    movement["graph"] = dict(event=event, selected=1, branches=[
        branch(1, 0, "contributes", "was attributable to", "local donations")])
    wording = inputs[4]["driver_1"]
    del wording["reason"]
    wording.update(phrases=[dict(node=1, phrase="local donations")])
    page, facts = submit(scoped(inputs), native=True)
    assert page.authorship.plan.drivers[0].movement.evidence == proof
    edge, = facts.explanations[0].change.attribution.graph.branches
    assert edge.reason.text == "local donations"
    assert "seasonal patterns" not in facts.drivers[0].description
