"""The relation owns the change. Its source event owns the reporting period."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan, plan_schema
from adaptive_document_agent.services.claim_facts import SingleChange
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_plan import submit


def single(when="in 2020", scope="FY2020", closing="2020-12-31", *, reason="local donations"):
    text = f"Project grants increased {when}, mainly due to {reason}."
    case = whole(text)
    driver, = case[3]["drivers"]
    driver["scope"] = scope
    rows = case[2].observations
    row, = [r for r in rows.values() if r.period == scope]
    rows[row.id] = row.model_copy(update=dict(period_end=closing, table_id=None, row_id=None))
    return case


def test_the_native_contract_never_offers_an_independent_movement_switch():
    schema = plan_schema(["a"]).wire_schema()
    defs = schema["$defs"]
    choices = defs["ExhibitPlan"]["properties"]["drivers"]["items"]["anyOf"]
    assert {opt["$ref"] for opt in choices} == {"#/$defs/DirectedDriver", "#/$defs/OtherDriver"}
    directed = defs["DirectedDriver"]["properties"]
    assert directed["relation"]["const"] == "reported_cause"
    assert directed["movement"]["$ref"].endswith("/Movement")
    other = defs["OtherDriver"]["properties"]
    assert other["movement"]["type"] == "null"
    assert "reported_cause" not in json.dumps(other)
    assert "ArchivedMovement" not in defs and "Driver" not in defs


@pytest.mark.parametrize("when,scope,close,literal", [
    ("in 2020", "FY2020", "2020-12-31", "2020"),
    ("in FY2020", "FY2020", "2020-06-30", "FY2020"),
    ("for the year ended June 30, 2020", "FY2020", "2020-06-30", "year ended June 30, 2020"),
    ("in the first six months of 2020", "6M2020", "2020-06-30", "first six months of 2020"),
    ("in the first 6 months of 2020", "6M2020", "2020-06-30", "first 6 months of 2020"),
    ("for the six months ended December 31, 2020", "6M2020", "2020-12-31", "six months ended December 31, 2020"),
])
def test_one_physical_period_survives_authoring_and_publication(when, scope, close, literal):
    case = single(when, scope, close)
    source, _, evidence, plan, _ = case
    original = deepcopy(plan)
    sealed = resolved(case)
    assert not sealed.levels and sealed.period.closing == close
    assert sealed.period.endpoint.source_period.text == literal
    assert sealed.period.endpoint.period == scope
    page, facts = submit(case, native=True)
    assert page.authorship.plan.model_dump() == original
    fact = facts.explanations[0]
    assert isinstance(fact.change, SingleChange)
    assert fact.change.period == sealed.period
    assert len(fact.rows) == 1 and "start" not in fact.record()["change"]
    item = facts.drivers[0]
    pages = [NS(page_number=1, text=source.pages[1])]
    validate_published_change(item, facts.coordinates, evidence.observations, pages)
    oid, = fact.rows
    row = evidence.observations[oid]
    evidence.observations[oid] = row.model_copy(update={"raw_value": "404"})
    with pytest.raises(ValueError, match="Stale"):
        validate_published_change(item, facts.coordinates, evidence.observations, pages)


@pytest.mark.parametrize("when,scope,closing", [
    ("in 2020", "FY2020", None),
    ("in 2020", "FY2020", "2020-03-31"),
    ("in 2020", "6M2020", "2020-12-31"),
    ("in the first six months of 2020", "FY2020", "2020-12-31"),
    ("in the first six months of 2020", "6M2020", "2020-12-31"),
    ("in the first three months of 2020", "6M2020", "2020-06-30"),
    ("on December 31, 2020", "FY2020", "2020-12-31"),
    ("for the year ended June 30, 2020", "FY2020", "2020-12-31"),
    ("in 2019", "FY2020", "2020-12-31"),
    ("from 2019 to 2020", "FY2020", "2020-12-31"),
    ("during the period", "FY2020", "2020-12-31"),
    ("in January 2020", "FY2020", "2020-12-31"),
])
def test_mismatches_and_dates_inside_reasons_do_not_supply_the_effect_period(when, scope, closing):
    with pytest.raises(ValueError):
        resolved(single(when, scope, closing, reason="local donations in 2020"))


@pytest.mark.parametrize("first,last,scope,month_day", [
    ("2018", "2020", "FY2018 to FY2020", "12-31"),
    ("first six months of 2019", "first six months of 2020", "6M2019 to 6M2020", "06-30"),
])
def test_comparisons_bind_the_same_calendar_semantics_at_both_ends(first, last, scope, month_day):
    verb = "increased" if scope.startswith("FY") else "decreased"
    case = whole(f"Project grants {verb} from {first} to {last}, mainly due to local donations.")
    driver = case[3]["drivers"][0]
    driver["scope"] = scope
    driver["movement"]["direction"] = verb[:-1]
    rows = case[2].observations
    for oid, row in list(rows.items()):
        if row.period in scope.split(" to "):
            rows[oid] = row.model_copy(update=dict(period_end=row.period[-4:] + "-" + month_day))
    edge = resolved(case)
    assert [level.source_period.text for level in edge.levels] == [first, last]
    assert [level.period for level in edge.levels] == scope.split(" to ")
    for oid in edge.rows:
        row = rows[oid]
        rows[oid] = row.model_copy(update=dict(period_end=row.period[-4:] + "-03-31"))
        with pytest.raises(ValueError):
            resolved(case)
        rows[oid] = row


def compound():
    # Use the same displayed three-point sequence as the ordinary directed driver.
    case = whole()
    driver, = case[3]["drivers"]
    driver["relation"] = dict(kind="operating_cause", display_subject="Project grants", passage="p1.1",
                              source_subject="project grants", source_activity="local donations",
                              timing="year ended June 30, 2018 to year ended June 30, 2020")
    return case


def test_archived_activity_is_verified_and_preserved_without_double_counting():
    case = compound()
    original = deepcopy(case[3])
    plan = ExhibitPlan.model_validate(original)
    evidence = resolved(case)
    locked = plan.writing_data({0: evidence})["drivers"]["driver_1"]
    assert locked["relation"] == "reported_cause"
    assert locked["movement"]["source_activity"] == "local donations"
    page, facts = submit(case)
    assert page.authorship.plan.model_dump() == case[3] == original
    fact, = facts.explanations
    assert fact.change.attribution.activity == evidence.activity
    assert fact.relation == "reported_cause" and len(evidence.activity.periods) == 2
    assert len(fact.change.intermediate) == 1
    assert json.loads(json.dumps(fact.record()))["change"] == fact.record()["change"]
    driver = facts.drivers[0]
    pages = [NS(page_number=1, text=case[0].pages[1])]
    validate_published_change(driver, facts.coordinates, case[2].observations, pages)
    proof = fact.change.attribution
    bad = replace(proof, activity=replace(proof.activity, source_activity="approvals"))
    driver._source_fact = replace(fact, change=replace(fact.change, attribution=bad))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, case[2].observations, pages)


@pytest.mark.parametrize("field,bad", [
    ("display_subject", "Fees"), ("source_subject", "Fees"), ("passage", "p1.2"),
    ("source_activity", "delayed approvals"), ("source_activity", "local"),
    ("timing", "year ended June 30, 2019 to year ended June 30, 2020"),
    ("timing", "year ended June 30, 2020 to year ended June 30, 2018"),
    ("timing", "year ended June 30, 2018 to year ended June 30, 2020 and prior periods"),
])
def test_do_not_discard_a_conflicting_secondary_role(field, bad):
    case = compound()
    case[3]["drivers"][0]["relation"][field] = bad
    with pytest.raises(ValueError):
        resolved(case)


def test_only_a_matching_activity_disambiguates_an_anchor_repeated_in_an_offset():
    case = compound()
    old = case[3]["drivers"][0]["movement"]["evidence"]
    text = old.replace("local donations.", "matching local donations. A reduction in local donations offset this.")
    case = (whole(text)[0], *case[1:])
    driver, = case[3]["drivers"]
    driver["movement"]["evidence"] = text
    driver["relation"]["source_activity"] = "matching local donations"
    assert resolved(case).activity.activity_span.text == "matching local donations"
    driver["relation"]["source_activity"] = "local donations"
    with pytest.raises(ValueError):
        resolved(case)
    driver["relation"] = "reported_cause"
    with pytest.raises(ValueError):
        resolved(case)


def test_nested_reason_preserves_intermediate_explanation_and_rejects_direct_substitution():
    case = single(reason="new partnerships, mainly because of local donations")
    edge = resolved(case)
    assert edge.causal.via[0].text.strip() == "new partnerships,"
    with pytest.raises(ValueError, match="intermediate"):
        submit(case)
    case[4]["driver_1"]["reason"] = "new partnerships, mainly because of local donations."
    submit(case)


@pytest.mark.parametrize("different", [
    "new partnerships, but fees increased because of local donations",
    "new partnerships while other groups qualified because of local donations",
    "new partnerships in 2018 because of local donations",
])
def test_a_neighboring_claim_cannot_become_a_causal_chain(different):
    with pytest.raises(ValueError):
        resolved(single(reason=different))


@pytest.mark.parametrize("anchor,reason", [
    ("local donations in 2020", "local donations."),
    ("local donations in February 2019", "local donations."),
    ("an increase of USD 2.0 million in local donations", "an increase in local donations."),
])
def test_qualitative_anchor_projection_does_not_change_the_evidence(anchor, reason):
    case = single(reason=anchor)
    case[3]["drivers"][0]["movement"]["anchor"] = anchor
    case[4]["driver_1"]["reason"] = reason
    edge = resolved(case)
    assert edge.causal.anchor.text == anchor
    assert not any(ch.isdigit() for part in edge.causal.anchor_parts() for ch in part.text)
    _, facts = submit(case)
    assert facts.explanations[0].change.attribution.anchor.text == anchor
    case[4]["driver_1"]["reason"] = "outside sponsorship."
    with pytest.raises(ValueError, match="anchor"):
        submit(case)
