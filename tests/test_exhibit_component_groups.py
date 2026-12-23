"""An effect has one component by construction, even after serialization and revalidation."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_interpretation import ChartInterpretation
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_author import planned_exhibits
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit, period_facts
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan, plan_schema, validate_plan
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_graph_components import EFFECT, WINDOW, component
from tests.test_exhibit_plan import scoped
from tests.test_exhibit_scopes import descriptive, packet


def group(*, adjacent=False):
    opening = WINDOW[:-1] + "."
    link = "This increase was attributable to" if adjacent else "attributable to"
    statement = f"{opening} {link} {EFFECT} driven by local donations."
    case = scoped(component(statement, window=opening) if adjacent else component())
    _, _, _, plan, copy = case
    part, = plan["drivers"]
    part["movement"]["graph"]["event"] = EFFECT
    effect = dict(subject="Overall funding", scope=part["scope"], passages=["p1.1"], movement=None,
                  relation=dict(kind="contributes_to", passage="p1.1", source_link=link))
    plan["drivers"] = [dict(component=part, effects=[effect])]
    copy["driver_2"] = dict(body="reports that project grants contributed to higher overall funding.",
                            mention="overall funding", link="name")
    return case


def run(case, native):
    source, catalog, evidence, plan, copy = case
    gateway = strict_gateway(dict(a=plan), dict(a=copy))
    with (patch.object(LLMGateway, "replays_responses", False),
          patch.object(gateway, "supports_strict_schema", return_value=native)):
        result = planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                                  dict(findings={"a": catalog}), (), ())
    assert len(gateway.client.calls) == 2
    return result.pages[0], packet(gateway.client.calls[1])["a"]


def compiled(case, page):
    source, catalog, evidence, *_ = case
    return compile_exhibit(page, source, catalog["driver_periods"], evidence.endpoints["a"],
                           observations=evidence.observations, pages=evidence.pages)


def ordered(plan):
    return plan_schema(["a"], fresh=True).model_validate(dict(a=plan)).a.ordered()


def check(case, plan):
    source, catalog, evidence, *_ = case
    options = catalog["driver_periods"]
    return validate_plan(plan, source, options, period_facts(options, evidence.endpoints["a"]),
                         evidence.observations, evidence.pages)


def test_fresh_schema_has_no_writable_positions_or_nested_effects():
    schema = plan_schema(list("abcdefgh"), fresh=True).wire_schema()
    assert "component_driver" not in json.dumps(schema)
    item = schema["$defs"]["ComponentGroup"]
    assert item["required"] == ["component", "effects"]
    assert "Effect" not in str(item["properties"]["component"])
    assert "ComponentGroup" not in str(schema["$defs"]["DependentEffect"])
    assert "component_driver" in json.dumps(plan_schema(["a"]).wire_schema())


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("adjacent", [False, True])
def test_component_and_effect_keep_distinct_proofs_and_copy_slots(native, adjacent):
    case = group(adjacent=adjacent)
    original = deepcopy(case[3])
    submitted = plan_schema(["a"], fresh=True).model_validate(dict(a=original)).a
    assert submitted.citations() == submitted.ordered().citations()
    assert check(case, submitted) == check(case, submitted.ordered())
    page, locked = run(case, native)
    assert original == case[3]
    drivers = locked["facts"]["drivers"]
    assert drivers["driver_1"]["movement"]["graph"]["event"] == EFFECT
    assert drivers["driver_2"]["relation"]["component_driver"] == 1
    assert drivers["driver_2"]["scope"] == drivers["driver_1"]["scope"]
    assert locked["original_passages"]["p1.1"] == case[0]["p1.1"].text
    saved = ChartInterpretation.model_validate_json(page.model_dump_json())
    facts = compiled(case, saved)
    assert compiled(case, page).record() == facts.record()
    assert saved.authorship.plan.model_dump() == ordered(original).model_dump()
    a, b = facts.explanations
    assert a.change.source_delta.text == "USD 2 million"
    assert (b.subject, b.component_driver, b.relation) == ("Overall funding", 1, "contributes_to")
    assert b.evidence[0].text == case[0]["p1.1"].text
    saved.authorship.plan.drivers[1].relation.source_link = "with"
    with pytest.raises(ValueError):
        compiled(case, saved)


def test_numbering_is_local_and_includes_every_prior_effect():
    raw = group()[3]
    first, = raw["drivers"]
    second = deepcopy(first)
    second["effects"][0]["subject"] = "Reserve allocation"
    raw["drivers"].append(second)
    before = deepcopy(raw)
    packet = plan_schema(["a", "b"], fresh=True).model_validate(dict(a=raw, b=raw))
    for page in (packet.a, packet.b):
        plan = page.ordered()
        assert [getattr(d.relation, "component_driver", None) for d in plan.drivers] == [None, 1, None, 3]
        assert page.model_dump() == before
    first["effects"].append(second["effects"][0])
    raw["drivers"] = [deepcopy(first["component"]), first]
    plan = ordered(raw)
    assert [d.relation.component_driver for d in plan.drivers[-2:]] == [2, 2]


@pytest.mark.parametrize("already_ordered", [False, True])
def test_retained_wording_uses_the_same_positions_and_cannot_change_the_component(already_ordered):
    case = group(adjacent=True)
    source, catalog, evidence, raw, copy = case
    submitted = plan_schema(["a"], fresh=True).model_validate(dict(a=raw)).a
    plan = submitted.ordered() if already_ordered else submitted
    retained = dict(a=SimpleNamespace(plan=plan, wording=copy))
    edits = {k: v for k, v in copy.items() if k.startswith("driver_")}
    gateway = strict_gateway(dict(a=edits))
    result = planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                              {}, (), (), retained=retained)
    assert len(gateway.client.calls) == 1
    assert compiled(case, result.pages[0]).explanations[1].component_driver == 1
    stale = submitted.ordered()
    stale.drivers[1].relation.component_driver = 2
    retained["a"].plan = stale
    with pytest.raises(LLMResponseError, match="earlier component"):
        planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                         {}, (), (), retained=retained)
    assert len(gateway.client.calls) == 1


@pytest.mark.parametrize("change", [
    lambda g, p, e: g.update(component=e),
    lambda g, p, e: g.update(component=deepcopy(g)),
    lambda g, p, e: g.update(effects=[]),
    lambda g, p, e: g.update(effects=[e]*4),
    lambda g, p, e: g.update(effects=[p]),
    lambda g, p, e: g.update(effects=[deepcopy(g)]),
    lambda g, p, e: e.update(movement=p["movement"]),
    lambda g, p, e: e.update(passages=[]),
    lambda g, p, e: e.pop("scope"),
    lambda g, p, e: e["relation"].pop("source_link"),
    lambda g, p, e: e["relation"].update(source_link=""),
    lambda g, p, e: e["relation"].update(kind="component_of"),
    lambda g, p, e: e["relation"].update(kind="reported_cause"),
    lambda g, p, e: e["relation"].update(component_driver=1),
    lambda g, p, e: e["relation"].update(component_driver=None),
    lambda g, p, e: p.update(relation=e["relation"], movement=None),
])
def test_invalid_wire_shapes_are_unrepresentable(change):
    raw = group()[3]
    g, = raw["drivers"]
    change(g, g["component"], g["effects"][0])
    with pytest.raises(ValidationError):
        ordered(raw)


def test_total_capacity_includes_nested_effects():
    raw = group()[3]
    raw["drivers"] *= 3
    with pytest.raises(ValidationError, match="four drivers"):
        ordered(raw)


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("field,value", [
    ("subject", "Project grants"), ("subject", "Missing measure"),
    ("scope", dict(kind="context")), ("passages", ["p2.1"]), ("passages", ["p1.1", "p1.1"]),
    ("passage", "p2.1"), ("source_link", "because of"), ("source_link", "and"),
    ("source_link", "driven by"), ("kind", "partly_offsets"),
])
def test_bad_effect_stops_the_whole_batch_before_wording(native, field, value):
    case = group()
    source, catalog, evidence, raw, _ = case
    effect = raw["drivers"][0]["effects"][0]
    target = effect if field in effect else effect["relation"]
    target[field] = value
    gateway = strict_gateway(dict(a=raw))
    with (patch.object(LLMGateway, "replays_responses", False),
          patch.object(gateway, "supports_strict_schema", return_value=native),
          pytest.raises(LLMResponseError)):
        planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                         dict(findings={"a": catalog}), (), ())
    assert len(gateway.client.calls) == 1
    assert gateway.validation_failure["validation"] == "exhibit_facts"


@pytest.mark.parametrize("position", [0, 1, 2, True, 3])
def test_legacy_self_forward_or_invalid_reference_is_never_renumbered(position):
    case = group()
    raw = ordered(case[3]).model_dump()
    raw["drivers"].reverse()
    raw["drivers"][0]["relation"]["component_driver"] = position
    before = deepcopy(raw)
    with pytest.raises(ValueError):
        check(case, ExhibitPlan.model_validate(raw))
    with pytest.raises(ValidationError):
        ordered(raw)
    assert before == raw


def description_case(text, link):
    _, catalog, evidence, plan, copy = scoped(descriptive())
    source = ExhibitPassages([dict(page=1, text=text)])
    part, = plan["drivers"]
    effect = dict(subject="program funding", passages=["p1.1"], scope=part["scope"],
                  relation=link, movement=None)
    plan["drivers"] = [dict(component=part, effects=[effect])]
    return source, catalog, evidence, plan, copy


@pytest.mark.parametrize("native", [True, False])
def test_explicit_membership_keeps_its_own_predicate_and_component_passage(native):
    link = dict(kind="component_of", passage="p1.1", component_passage="p1.1",
                source_whole="program funding", source_component="project grants", source_link="includes")
    case = description_case("The program funding includes project grants.", link)
    predicate = "as one component of program funding"
    case[4]["driver_2"] = dict(wording=dict(body=f"describes project grants {predicate}.",
                                            mention="program funding", link="name"), predicate=predicate)
    check(case, ordered(case[3]))
    page, _ = run(case, native)
    assert page.declaration.drivers[1].relation.predicate == predicate
    assert compiled(case, page).explanations[1].membership.source_link.text == "includes"
    for key in ("source_component", "source_whole", "source_link", "passage", "component_passage"):
        edited = deepcopy(case[3])
        edited["drivers"][0]["effects"][0]["relation"][key] = "unrelated"
        with pytest.raises(ValueError):
            check(case, ordered(edited))


@pytest.mark.parametrize("text", [
    "Program funding was not offset by project grants.",
    "Program funding was offset by renewals. Project grants funded other activities.",
    "Program funding was offset by project grants. Program funding was offset by project grants.",
    "Project grants were offset by other items. Program funding was unchanged.",
])
def test_cross_sentence_ambiguous_or_negated_link_is_rejected(text):
    case = description_case(text, dict(kind="partly_offsets", passage="p1.1", source_link="offset by"))
    with pytest.raises(ValueError):
        check(case, ordered(case[3]))


def test_explicit_offset_is_not_a_contribution():
    link = dict(kind="partly_offsets", passage="p1.1", source_link="offset by")
    case = description_case("Program funding was offset by project grants.", link)
    check(case, ordered(case[3]))
    link["kind"] = "contributes_to"
    with pytest.raises(ValueError):
        check(case, ordered(case[3]))
