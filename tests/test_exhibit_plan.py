"""Independent wire contracts and source validation for exhibit authoring."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_author import ExhibitEvidence, planned_exhibits, preflight_protocol
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit, period_facts
from adaptive_document_agent.agent.exhibit_scopes import PeriodCatalog, archived_label
from adaptive_document_agent.agent.exhibit_plan import Authorship, ExhibitPlan, plan_schema, wording_schema
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from tests.test_change_series import FLOW, LIST, series
from tests.test_exhibit_evidence_budget import strict_gateway


def sample(text=FLOW, kind="FY"):
    rows = series(kind)
    ids = [r.id for r in rows]
    endpoints = {}
    result = NS(document=NS(pages=[]), observations=rows, validation_warnings=[])
    options = driver_periods(result, ids[:3], ids[3:], evidence=endpoints)
    catalog = dict(rows=[], companion_rows=[], printed_comparison="", printed_rate="",
                   displayed_assurance="", driver_periods=options)
    source = ExhibitPassages([dict(page=1, text=text), dict(page=2, text="Unrelated material.")])
    evidence = ExhibitEvidence({"a": endpoints}, {r.id: r for r in rows}, [], result,
                               {"a": dict(insight=dict(id="grants"))})
    connector = "mainly due to" if kind == "FY" else "primarily attributable to"
    effect, _ = text.split(connector, 1)
    plan = dict(judgment=dict(subject="Project grants", role="risk_test", passages=["p1.1"]),
                qualification=dict(subject="Donations", role="uncertainty", passages=["p1.1"], contrast=None),
                drivers=[dict(subject="Project grants", relation="reported_cause", passages=["p1.1"],
                    scope=f"{rows[0].period} to {rows[2].period}",
                    movement=dict(display_subject="Project grants", direction="increase", passage="p1.1",
                                  effect=effect.strip(), connector=connector, cause="local donations.",
                                  anchor="local donations", window=None))])
    copy = dict(judgment=dict(wording=dict(body="Can project grants cover the program?",
                     mention="project grants", link="name"), arguments=[]),
                qualification=dict(wording=dict(body="Donations remain uncertain.", mention="Donations",
                                                link="name"), modifiers=[]),
                driver_1=dict(form="statement", link="due to", emphasis="", reason="local donations."))
    return source, catalog, evidence, plan, copy


def scoped(case):
    source, catalog, evidence, plan, copy = case
    options = catalog["driver_periods"]
    menu = PeriodCatalog.build(options, period_facts(options, evidence.endpoints["a"]))
    typed = deepcopy(plan)
    for driver in typed["drivers"]:
        driver["scope"] = menu.select(driver["scope"]).selection.model_dump()
    return source, catalog, evidence, typed, copy


def submit(case, native=False):
    source, catalog, evidence, plan, copy = case
    gateway = strict_gateway(dict(a=plan), dict(a=copy))
    with patch.object(gateway, "supports_strict_schema", return_value=native):
        result = planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                                  dict(findings={"a": catalog}), (), ())
    assert len(gateway.client.calls) == 2
    packet = json.loads(gateway.client.calls[1][-1]["content"].split("\n", 1)[1].rsplit("\n", 1)[0])
    assert set(packet["a"]["original_passages"]) == set(ExhibitPlan.model_validate(plan).citations())
    assert "Unrelated material." not in str(packet)
    expected = dict(plan=plan, wording=copy)
    scopes = [item["scope"] for item in plan["drivers"]]
    if any(isinstance(item, dict) for item in scopes):
        options = catalog["driver_periods"]
        menu = PeriodCatalog.build(options, period_facts(options, evidence.endpoints["a"]))
        choices = [menu.select(d.scope) for d in ExhibitPlan.model_validate(plan).drivers]
        expected["periods"] = [choice.model_dump(mode="json") for choice in choices]
        labels = [choice.label for choice in choices]
    else:
        labels = [archived_label(scope) for scope in scopes]
    assert [driver["scope"] for driver in packet["a"]["facts"]["drivers"].values()] == labels
    page, = result.pages
    facts = compile_exhibit(page, source, catalog["driver_periods"], evidence.endpoints["a"],
                            observations=evidence.observations, pages=evidence.pages)
    assert facts.record()["authorship"] == expected
    return page, facts


def test_two_closed_schemas_have_disjoint_responsibilities():
    preflight_protocol()
    *_, plan, copy = sample()
    facts = plan_schema(["a"])
    assert "wording" not in json.dumps(facts.wire_schema())
    prose = wording_schema(dict(a=ExhibitPlan.model_validate(plan)))
    prose.wire_schema()
    with pytest.raises(ValidationError):
        facts.model_validate(dict(a=dict(plan, wording=copy)))
    for field in ("scope", "subject", "passages", "direction", "relation", "movement"):
        with pytest.raises(ValidationError):
            prose.model_validate(dict(a=dict(copy, driver_1=dict(copy["driver_1"], **{field: "other"}))))
    with pytest.raises(ValidationError):
        prose.model_validate(dict(a=dict(copy, driver_2=copy["driver_1"])))


@pytest.mark.parametrize("text,kind", [(FLOW, "FY"), (LIST, "date")])
@pytest.mark.parametrize("native", [True, False])
def test_distinct_voices_keep_identical_subject_series_and_source_offsets(text, kind, native):
    case = sample(text, kind)
    source, _, evidence, plan, copy = case
    edges = []
    for voice, link in [("statement", "due to"), ("reference", "to")]:
        copy["driver_1"].update(form=voice, link=link)
        with patch("adaptive_document_agent.agent.exhibit_changes._visible", side_effect=AssertionError):
            page, facts = submit(case, native)
            owner, = facts.explanations
            edge = owner.change
            edges.append(edge)
            actual = NS(page_number=1, text=text)
            validate_published_change(facts.drivers[0], facts.coordinates, evidence.observations, [actual])
            for ref in (edge.source_comparison, edge.source_direction, edge.source_cause,
                        edge.attribution.connector, edge.attribution.anchor):
                assert source.pages[ref.page][ref.start:ref.end] == ref.text
            stale = facts.drivers[0].model_copy()
            stale._source_fact = replace(owner, change=replace(edge, intermediate=()))
            with pytest.raises(ValueError):
                validate_published_change(stale, facts.coordinates, evidence.observations, [actual])
            assert Authorship.model_validate_json(page.authorship.model_dump_json()).project() == page.declaration
    first, second = edges
    assert first.visible != second.visible
    assert first.intermediate == second.intermediate and len(first.intermediate) == 1
    assert first.start == second.start and first.end == second.end and first.source_cause == second.source_cause


@pytest.mark.parametrize("field,value", [
    ("direction", "decrease"), ("display_subject", "Awards"), ("passage", "p2.1"),
    ("anchor", "approvals"), ("cause", "delayed approvals."), ("connector", "because of"),
    ("effect", "Travel rose"), ("scope", "FY2018 to FY2019"), ("subject", "Grants"),
    ("relation", "definition"), ("movement", None),
])
def test_one_invalid_plan_blocks_every_page_before_wording(field, value):
    source, catalog, evidence, plan, _ = sample()
    wrong = deepcopy(plan)
    driver, = wrong["drivers"]
    (driver if field in driver else driver["movement"])[field] = value
    gateway = strict_gateway(dict(a=plan, b=wrong))
    evidence.entries["b"] = dict(insight=dict(id="other"))
    evidence.endpoints["b"] = evidence.endpoints["a"]
    with pytest.raises(LLMResponseError):
        planned_exhibits(gateway, ["a", "b"], {}, {"a": catalog, "b": catalog}, source, evidence, {}, (), ())
    assert len(gateway.client.calls) == 1
    failure, = gateway.validation_failure["failures"]
    assert failure["finding"] == "b" and "drivers[0]" in failure["problems"]
    assert failure["submitted"] == dict(plan=wrong, wording=None)


def test_alias_needs_matching_levels_and_cause_cannot_move_to_another_period():
    case = sample(FLOW.replace("Project grants", "Local awards"))
    _, _, evidence, plan, copy = case
    plan["drivers"][0]["subject"] = "Local awards"
    submit(case)
    copy["driver_1"]["reason"] = "delayed approvals."
    with pytest.raises(ValueError, match="anchor"):
        submit(case)
    copy["driver_1"]["reason"] = "local donations."
    row = list(evidence.observations.values())[1]
    evidence.observations[row.id] = row.model_copy(update=dict(value=row.value + 200000))
    with pytest.raises(LLMResponseError, match="amount"):
        submit(case)


def test_contrast_distinguishes_a_part_from_its_joint_disclosure():
    source, catalog, evidence, plan, copy = sample()
    extra = [dict(page=3, text="Local and external donations support the program."),
             dict(page=4, text="External donations are discretionary.")]
    source = ExhibitPassages([dict(page=i, text=t) for i, t in source.pages.items()] + extra)
    plan["qualification"] = dict(subject="External donations", role="scope_limit", passages=["p3.1", "p4.1"],
        contrast=dict(group="local and external donations", group_passage="p3.1",
                      item="external donations", item_passage="p4.1"))
    body = "The total covers local and external donations together. It cannot establish external donations alone."
    copy["qualification"]["wording"] = dict(body=body, mention="external donations", link="name")
    case = source, catalog, evidence, plan, copy
    _, facts = submit(case)
    assert facts.limitation.text == body
    assert facts.limitation.mention.start == body.rindex("external donations")
    for changed in (body.split(".")[0], body + " Check external donations."):
        copy["qualification"]["wording"]["body"] = changed
        with pytest.raises(ValueError, match="individual"):
            Authorship.model_validate(dict(plan=plan, wording=copy)).project()
    plan["qualification"]["contrast"]["item_passage"] = "p3.1"
    with pytest.raises(LLMResponseError, match="individual"):
        submit(case)


def test_component_uses_the_interval_but_never_the_parent_delta_or_cause():
    window = ("Overall funding increased from USD 5 million as of June 30, 2018 "
              "to USD 8 million as of June 30, 2020.")
    effect = "An increase of USD 2 million in project grants"
    text = f"{window} {effect} primarily attributable to local donations."
    case = sample(text, "date")
    movement = case[3]["drivers"][0]["movement"]
    movement.update(window=window, effect=effect)
    _, facts = submit(case)
    edge = facts.explanations[0].change
    assert edge.source_delta.text == "USD 2 million"
    assert not edge.start.source_amount and not edge.end.source_amount
    assert edge.attribution.window.text == window
    for wrong in ("3", "1"):
        changed = text.replace("USD 2", "USD " + wrong)
        bad = sample(changed, "date")
        bad[3]["drivers"][0]["movement"].update(window=window, effect=effect.replace("USD 2", "USD " + wrong))
        with pytest.raises(LLMResponseError, match="amount"):
            submit(bad)


def test_no_invented_second_endpoint_or_invented_primary_cause():
    text = "Project grants increased for the year ended June 30, 2020, mainly due to local donations."
    case = sample(text)
    driver, = case[3]["drivers"]
    driver["scope"] = "FY2020"
    _, facts = submit(case)
    fact, = facts.explanations
    from adaptive_document_agent.services.claim_facts import SingleChange
    assert isinstance(fact.change, SingleChange)
    assert fact.rows == (fact.change.period.endpoint.observation,)
    assert fact.change.period.endpoint.source_period.text == "year ended June 30, 2020"
    assert not hasattr(fact.change, "start")
    driver["scope"] = "FY2019"
    with pytest.raises(LLMResponseError, match="period"):
        submit(case)
    # Moving a modifier between archived fields does not change its evidence.
    case = sample()
    movement = case[3]["drivers"][0]["movement"]
    movement.update(connector="due to", effect=movement["effect"] + " mainly")
    case[4]["driver_1"]["emphasis"] = "primarily"
    submit(case)
    # Remove it from the actual source to test unsupported emphasis.
    case = (ExhibitPassages([dict(page=1, text=FLOW.replace("mainly due to", "due to"))]), *case[1:])
    movement["effect"] = movement["effect"].removesuffix(" mainly")
    with pytest.raises(ValueError, match="primary cause"):
        submit(case)


def test_no_new_numeric_or_semantic_permission_from_an_explicit_subject():
    case = sample()
    source, catalog, evidence, plan, copy = case
    plan["drivers"][0]["movement"]["effect"] = plan["drivers"][0]["movement"]["effect"].removeprefix("Project ")
    plan["drivers"][0]["subject"] = "grants"
    with pytest.raises(LLMResponseError, match="inside another subject"):
        submit(case)
    case = sample()
    case[4]["driver_1"]["reason"] = "local donations. Membership declined."
    with pytest.raises(ValueError, match="independent statement"):
        submit(case)


def test_a_wording_only_revision_cannot_rewrite_the_plan_or_question():
    case = sample()
    source, catalog, evidence, plan, copy = case
    page, _ = submit(case)
    revised = dict(copy["driver_1"], reason="additional local donations.")
    mock = strict_gateway(dict(a=dict(driver_1=revised)))
    corrected = planned_exhibits(mock, ["a"], {}, {"a": catalog}, source, evidence,
                                 {"owners": {"a": {"issue": "Clarify the reason"}}}, (), (),
                                 retained={"a": page.authorship})
    assert len(mock.client.calls) == 1
    after, = corrected.pages
    assert after.authorship.plan == page.authorship.plan
    assert after.judgment == page.judgment and after.qualification == page.qualification
    assert after.drivers[0].description.endswith(revised["reason"])
    assert page.authorship.wording == copy
    schema = wording_schema({"a": page.authorship.plan}, drivers_only=True)
    assert set(schema.model_fields["a"].annotation.model_fields) == {"driver_1"}


def test_nonmonetary_series_uses_literal_periods_without_fabricating_amounts():
    from tests.test_topic_coverage_review import _observation

    text = "Volunteer hours increased from FY2018 to FY2020, mainly due to local donations."
    source, catalog, evidence, plan, copy = sample(text)
    rows = [_observation("Volunteer hours", "FY2018", 12), _observation("Volunteer hours", "FY2020", 24)]
    evidence.result.observations = rows
    evidence.observations.clear()
    evidence.observations.update({r.id: r for r in rows})
    catalog["driver_periods"] = driver_periods(evidence.result, list(evidence.observations),
                                               evidence=evidence.endpoints["a"])
    driver, = plan["drivers"]
    driver["subject"] = driver["movement"]["display_subject"] = "Volunteer hours"
    plan["judgment"]["subject"] = "Volunteer hours"
    copy["judgment"]["wording"].update(body="Can volunteer hours cover the program?", mention="volunteer hours")
    _, facts = submit((source, catalog, evidence, plan, copy))
    edge = facts.explanations[0].change
    assert edge.start.raw == "12" and edge.end.raw == "24"
    assert not edge.start.source_amount and not edge.end.source_amount
    driver["movement"]["display_subject"] = "Total hours"
    with pytest.raises(LLMResponseError):
        submit((source, catalog, evidence, plan, copy))
