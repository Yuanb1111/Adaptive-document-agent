"""Causality belongs to the annotated source and the selected observations, not a prose cut."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_facts import period_facts
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan, plan_schema, validate_plan
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from tests.test_change_series import FLOW, LIST
from tests.test_exhibit_plan import sample, submit


def whole(text=FLOW, kind="FY"):
    source, catalog, evidence, plan, copy = sample(FLOW if kind == "FY" else LIST, kind)
    source = ExhibitPassages([dict(page=1, text=text)])
    movement = plan["drivers"][0]["movement"]
    for key in ("connector", "cause", "effect"):
        del movement[key]
    movement.update(evidence=text, source_subject="Project grants")
    return source, catalog, evidence, plan, copy


def resolved(case):
    source, catalog, evidence, plan, _ = case
    options = catalog["driver_periods"]
    coords = period_facts(options, evidence.endpoints["a"])
    return validate_plan(ExhibitPlan.model_validate(plan), source, options, coords, evidence.observations, [])[0]


def test_fresh_schema_only_advertises_the_unsplit_source():
    schema = plan_schema(["a", "b"])
    native = schema.wire_schema()
    assert not {"connector", "cause", "effect"}.intersection(native["$defs"]["Movement"]["properties"])
    assert "ArchivedMovement" not in json.dumps(native)
    assert {"evidence", "anchor", "source_subject", "direction", "window"} <= set(
        native["$defs"]["Movement"]["required"])
    plan = whole()[3]
    assert schema.model_validate({"a": plan, "b": plan}).a.model_dump() == plan
    plan["drivers"][0]["movement"]["connector"] = "ignored"
    with pytest.raises(ValidationError):
        ExhibitPlan.model_validate(plan)


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("text,kind", [(FLOW, "FY"), (LIST, "date")])
def test_full_evidence_survives_projection_serialization_and_publication(text, kind, native):
    case = whole(text, kind)
    source, _, evidence, plan, _ = case
    snapshot = deepcopy(plan)
    page, facts = submit(case, native=native)
    assert page.authorship.plan.model_dump() == plan == snapshot
    edge = facts.explanations[0].change
    sealed = resolved(case)
    assert sealed.causal.subject == edge.start.source_name
    assert sealed.causal.reason == edge.source_cause
    assert sealed.levels == (edge.start, *edge.intermediate, edge.end)
    assert edge.attribution.excerpt.text == text
    for ref in (edge.source_direction, edge.attribution.anchor, edge.source_cause,
                edge.attribution.excerpt, edge.attribution.connector, edge.start.source_name):
        assert source.pages[ref.page][ref.start:ref.end] == ref.text
    pages = [NS(page_number=1, text=text)]
    validate_published_change(facts.drivers[0], facts.coordinates, evidence.observations, pages)
    wrong = replace(edge.attribution, excerpt=replace(edge.attribution.excerpt, start=1))
    stale = facts.drivers[0].model_copy()
    stale._source_fact = replace(facts.explanations[0], change=replace(edge, attribution=wrong))
    with pytest.raises(ValueError, match="Stale"):
        validate_published_change(stale, facts.coordinates, evidence.observations, pages)


@pytest.mark.parametrize("text,kind", [(FLOW, "FY"), (LIST, "date")])
def test_archived_cuts_inside_names_modifiers_or_punctuation_do_not_change_evidence(text, kind):
    case = sample(text, kind)
    old = case[3]["drivers"][0]["movement"]
    expected = resolved(case)
    literal = expected.causal.excerpt.text
    for first in (1, 7, literal.index("million"), literal.index("local")-3):
        for second in (first+1, min(first+23, len(literal)-1)):
            old.update(effect=literal[:first], connector=literal[first:second], cause=literal[second:])
            submitted = deepcopy(case[3])
            assert resolved(case) == expected
            assert case[3] == submitted


def test_one_passage_with_multiple_reasons_retains_the_selected_period_and_marker():
    case = whole()
    first = resolved(case)
    driver = case[3]["drivers"][0]
    driver.update(scope="6M2019 to 6M2020")
    with pytest.raises(ValueError):
        resolved(case)
    driver["movement"].update(direction="decrease", anchor="delayed approvals")
    second = resolved(case)
    assert first.causal.excerpt == second.causal.excerpt
    assert first.causal.reason.end < second.causal.event.start
    assert [level.period for level in second.levels] == ["6M2019", "6M2020"]
    assert second.causal.marker.text == "decreased"
    case[4]["driver_1"]["reason"] = "delayed approvals."
    submit(case)


def test_reason_can_precede_the_effect_or_resume_in_the_next_sentence():
    leading = "Because of local donations, " + FLOW.split(", mainly due to")[0] + "."
    case = whole(leading)
    first = resolved(case).causal
    assert first.anchor.end < first.subject.start < first.marker.start
    submit(case)
    appended = LIST + " A later transaction partly offset the increase."
    resumed = resolved(whole(appended, "date")).causal
    assert resumed.excerpt.text == appended
    assert "transaction" not in resumed.reason.text
    assert resumed.marker.text == "increases"


def test_signed_sequence_and_parallel_lists_can_both_resume_without_a_fixed_verb_position():
    source = FLOW.split(", mainly due to")[0] + ". The increase in project grants was due to local donations."
    sequence = resolved(whole(source))
    assert [row.period for row in sequence.levels] == ["FY2018", "FY2019", "FY2020"]
    assert sequence.causal.reason.text == "local donations."
    resumed = source.replace("The increase in project grants was", "This rise was")
    assert resolved(whole(resumed)).levels == sequence.levels
    reordered = LIST.replace("The increases in project grants were", "The reported increases in project grants were")
    assert resolved(whole(reordered, "date")).causal.anchor.text == "local donations"


@pytest.mark.parametrize("changed,kind", [
    (LIST.replace("increases in project grants", "increases in income"), "date"),
    (LIST.replace("increases in project grants", "increases in project grants and income"), "date"),
    (LIST.replace("increases in project grants", "decreases in project grants"), "date"),
    (FLOW.replace("Project grants increased", "Project grants were stable but fees increased"), "FY"),
    (FLOW.replace("Project grants increased", "Project grants and fees increased"), "FY"),
    (FLOW.replace(", mainly due to", ". This increase in fees was due to"), "FY"),
])
def test_a_different_or_joint_subject_cannot_own_the_attribution(changed, kind):
    with pytest.raises(ValueError):
        resolved(whole(changed, kind))


def test_independent_source_name_and_display_name_have_to_be_proved():
    case = whole(FLOW.replace("Project grants", "Local grants"))
    movement = case[3]["drivers"][0]["movement"]
    with pytest.raises(ValueError):
        resolved(case)
    movement["source_subject"] = "Local grants"
    assert resolved(case).levels[0].source_name.text == "Local grants"
    case[3]["drivers"][0]["subject"] = "Unrelated program"
    with pytest.raises(ValueError):
        resolved(case)


def test_the_same_rounded_path_cannot_disambiguate_an_alias():
    case = whole(FLOW.replace("Project grants", "Local grants"))
    case[3]["drivers"][0]["movement"]["source_subject"] = "Local grants"
    evidence = case[2]
    for oid, row in list(evidence.observations.items()):
        shifted = row.model_copy(update=dict(id="second-" + oid, metric_original="Regional grants"))
        evidence.observations[shifted.id] = shifted
    for label, groups in list(evidence.endpoints["a"].items()):
        evidence.endpoints["a"][label] = list(groups) + [tuple("second-" + oid for oid in pair) for pair in groups]
    with pytest.raises(ValueError, match="cannot distinguish"):
        resolved(case)
    text = FLOW.replace("Project grants", "Regional grants")
    case[3]["drivers"][0]["movement"].update(source_subject="Regional grants", evidence=text)
    source = ExhibitPassages([dict(page=1, text=text)])
    with pytest.raises(ValueError, match="another displayed measure"):
        resolved((source, *case[1:]))


@pytest.mark.parametrize("changed", [
    FLOW.replace("mainly due to", "concurrent with"),
    FLOW.replace("mainly due to", "not due to"),
    FLOW.replace("mainly due to local donations", "due to demand. The report also discusses local donations"),
    FLOW.replace("USD 2.0", "USD 4.0"),
    FLOW.replace("June 30, 2019", "June 30, 2016"),
    FLOW.replace("further increased", "further decreased"),
    FLOW.replace("local donations", "local donations and local donations"),
    FLOW.replace("mainly due to", "due to growth because of"),
])
def test_cooccurrence_negation_ambiguity_and_mismatched_rows_do_not_authorize_copy(changed):
    with pytest.raises(LLMResponseError):
        submit(whole(changed))


def test_same_subject_can_be_inherited_only_inside_the_same_source_statement():
    clause = FLOW.split(", mainly due to")[0] + ", mainly because of local donations."
    prior = "Project grants were available nationwide"
    remainder = clause.removeprefix("Project grants ")
    case = whole(prior + " and " + remainder)
    case[3]["drivers"][0]["movement"]["evidence"] = remainder
    edge = resolved(case)
    assert edge.causal.subject.text == "Project grants"
    assert edge.causal.subject.end < edge.causal.excerpt.start
    broken = whole(prior + ". " + remainder)
    broken[3]["drivers"][0]["movement"]["evidence"] = remainder
    with pytest.raises(ValueError):
        resolved(broken)
