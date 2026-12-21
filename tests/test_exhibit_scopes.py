"""Issued period identities survive both gateway routes and are checked again for publication."""
from copy import deepcopy
import json
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_driver_periods import CONTEXT
from adaptive_document_agent.agent.exhibit_author import planned_exhibits
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit, period_facts
from adaptive_document_agent.agent.exhibit_plan import Authorship, ExhibitPlan, plan_schema, validate_plan
from adaptive_document_agent.agent.exhibit_scopes import PeriodCatalog
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from adaptive_document_agent.services.llm.gateway import LLMGateway
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_graph import graph_case
from tests.test_exhibit_plan import sample, scoped, submit


def descriptive(scope="context_only", relation="definition"):
    case = sample()
    driver, = case[3]["drivers"]
    driver.update(scope=scope, relation=relation, movement=None)
    case[4]["driver_1"] = dict(body="Describes project grants funded by local donations.",
                                mention="project grants", link="name")
    return case


def menu(case):
    opts = case[1]["driver_periods"]
    return PeriodCatalog.build(opts, period_facts(opts, case[2].endpoints["a"]))


def packet(messages):
    return json.loads(messages[-1]["content"].split("\n", 1)[1].rsplit("\n", 1)[0])


@pytest.mark.parametrize("scope", ["context_only", CONTEXT])
@pytest.mark.parametrize("relation", ["definition", "reported_context", "source_assessment"])
def test_old_category_and_caption_remain_distinct_inputs_with_the_same_undated_meaning(scope, relation):
    case = descriptive(scope, relation)
    original = deepcopy(case[3])
    page, facts = submit(case, native=True)
    assert original == case[3] == facts.record()["authorship"]["plan"]
    assert page.declaration.drivers[0].scope == facts.drivers[0].scope == CONTEXT
    assert facts.explanations[0].scope == CONTEXT and not facts.explanations[0].rows
    assert "context_only" not in str(facts.record()["declaration"])


@pytest.mark.parametrize("relation", ["definition", "reported_context", "source_assessment"])
def test_legacy_context_cannot_claim_a_pair(relation):
    with pytest.raises(LLMResponseError, match="comparison"):
        submit(descriptive("FY2018 to FY2020", relation))


@pytest.mark.parametrize("bad", ["context_only", CONTEXT, "context", "single_periods", "no period"])
def test_context_is_never_a_cause_endpoint(bad):
    case = graph_case()
    case[3]["drivers"][0]["scope"] = bad
    with pytest.raises(LLMResponseError):
        submit(case)


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("repair", [True, False])
@pytest.mark.parametrize("kind", ["context", "single", "comparison"])
def test_wire_uses_a_typed_option_and_copy_uses_its_verified_label(native, repair, kind):
    old = graph_case() if kind == "comparison" else descriptive("FY2019" if kind == "single" else "context_only")
    selected = menu(old).select(old[3]["drivers"][0]["scope"])
    source, catalog, evidence, plan, copy = scoped(old)
    original = deepcopy(plan)
    gateway = strict_gateway(dict(a=plan), dict(a=copy))
    payload = (dict(owners={"a": dict(finding=catalog, issue="Check the scope")}) if repair
               else dict(findings={"a": catalog}))
    snapshot = deepcopy(payload)
    with (patch.object(LLMGateway, "replays_responses", False),
          patch.object(gateway, "supports_strict_schema", return_value=native),
          patch.object(gateway.client, "generate_structured", wraps=gateway.client.generate_structured) as calls):
        result = planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence, payload, (), ())
    assert payload == snapshot and len(gateway.client.calls) == 2
    messages, schema = calls.call_args_list[0].args
    assert issubclass(schema, StrictStructuredOutput) == native
    assert schema.model_json_schema() == plan_schema(["a"], fresh=True).wire_schema()
    supplied = packet(messages)
    finding = supplied["owners"]["a"]["finding"] if repair else supplied["findings"]["a"]
    assert finding["driver_periods"] == menu(old).packet()
    assert "context_only" not in str(messages)
    assert plan["drivers"][0]["scope"] == selected.selection.model_dump()
    locked = packet(gateway.client.calls[1])["a"]["facts"]["drivers"]["driver_1"]
    assert (locked["scope"], locked["scope_kind"]) == (selected.label, kind)
    page, = result.pages
    saved = Authorship.model_validate(json.loads(page.authorship.model_dump_json()))
    assert saved.plan.model_dump() == plan == original and saved.periods == [selected]
    assert saved.project() == page.declaration
    compiled = compile_exhibit(page, source, catalog["driver_periods"], evidence.endpoints["a"],
                               observations=evidence.observations, pages=evidence.pages)
    assert compiled.explanations[0].scope == selected.label
    assert compiled.record()["authorship"]["plan"] == original


@pytest.mark.parametrize("item", [
    "the reported measure", "context_only", "FY2019", {"kind": "context", "option": None},
    {"kind": "context", "label": CONTEXT}, {"kind": "single"}, {"kind": "single", "option": 1},
    {"kind": "comparison", "option": "unused"}, {"kind": "single", "option": ""},
])
def test_fresh_descriptions_reject_strings_malformed_references_and_comparisons(item):
    plan = descriptive()[3]
    plan["drivers"][0]["scope"] = item
    with pytest.raises(ValidationError):
        plan_schema(["a"], fresh=True).model_validate(dict(a=plan))


def test_background_has_no_slot_in_a_change_declaration():
    plan = graph_case()[3]
    plan["drivers"][0]["scope"] = dict(kind="context")
    with pytest.raises(ValidationError):
        plan_schema(["a"], fresh=True).model_validate(dict(a=plan))


@pytest.mark.parametrize("tamper", ["type", "foreign", "caption", "lookup", "missing"])
def test_unissued_or_mislabelled_choice_fails_before_wording(tamper):
    old = descriptive("FY2019")
    source, catalog, evidence, plan, copy = scoped(old)
    scope = plan["drivers"][0]["scope"]
    if tamper == "type":
        scope["option"] = menu(old).select("FY2018 to FY2019").selection.option
    elif tamper == "foreign":
        # Same printed date, other observations.
        options = catalog["driver_periods"]
        endpoints = {label: [tuple("other-"+row for row in group) for group in groups]
                     for label, groups in evidence.endpoints["a"].items()}
        foreign = PeriodCatalog.build(options, period_facts(options, endpoints))
        scope["option"] = foreign.select("FY2019").selection.option
    elif tamper == "caption":
        scope["option"] = "FY2019"
    elif tamper == "lookup":
        scope["option"] = "context_only"
    else:
        del scope["option"]
    gateway = strict_gateway(dict(a=plan), dict(a=copy))
    with patch.object(LLMGateway, "replays_responses", False), pytest.raises(LLMResponseError):
        planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence,
                         dict(findings={"a": catalog}), (), ())
    assert len(gateway.client.calls) == 1
    if tamper != "missing":
        failure, = gateway.validation_failure["failures"]
        assert failure["submitted"] == dict(plan=plan, wording=None)


@pytest.mark.parametrize("change", ["removed", "label", "evidence", "role", "selection", "rows"])
def test_period_proofs_are_verified_after_storage(change):
    case = scoped(descriptive("FY2019"))
    source, catalog, evidence, plan, _ = case
    with patch.object(LLMGateway, "replays_responses", False):
        page, facts = submit(case)
    saved = facts.record()["authorship"]
    proof = saved["periods"][0]
    if change == "removed":
        del saved["periods"]
    elif change == "label":
        proof["label"] = "FY2018"
    elif change == "evidence":
        proof["groups"] = [["unknown"]]
    elif change == "role":
        proof["kind"] = "context"
    elif change == "selection":
        saved["plan"]["drivers"][0]["scope"] = dict(kind="context")
    else:
        proof["groups"] = [["unknown"]]
        saved["plan"]["drivers"][0]["scope"] = Authorship.model_validate(saved).periods[0].selection.model_dump()
    with pytest.raises(ValueError):
        Authorship.model_validate(saved).verify(page.declaration, source, catalog["driver_periods"],
                                                facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("change", ["reversed", "unrelated", "duplicate", "category", "context", "single"])
def test_catalog_refuses_incoherent_date_and_evidence_groups(change):
    _, catalog, evidence, _, _ = sample()
    options, endpoints = catalog["driver_periods"], evidence.endpoints["a"]
    pair = "FY2018 to FY2020"
    rows, = endpoints[pair]
    if change == "reversed":
        endpoints[pair] = [rows[::-1]]
    elif change == "unrelated":
        endpoints[pair] = [(rows[0], "unknown")]
    elif change == "duplicate":
        endpoints[pair].append(rows)
    elif change == "category":
        options["comparisons"].append("FY2018")
    elif change == "context":
        options["context_only"] = "FY2018"
    else:
        endpoints["FY2020"] = endpoints["FY2018"]
    with pytest.raises(ValueError):
        PeriodCatalog.build(options, period_facts(options, endpoints))


@pytest.mark.parametrize("typed", [False, True])
@pytest.mark.parametrize("edit", [
    dict(period="FY2023"), dict(period_type="interim_flow"), dict(validation_status="ambiguous"),
    dict(evidence=[]), dict(value=None), dict(id="foreign"), dict(raw_value=""),
])
def test_even_a_nondirectional_single_scope_rechecks_its_current_cell(typed, edit):
    case = descriptive("FY2019")
    source, catalog, evidence, plan, _ = scoped(case) if typed else case
    opts = catalog["driver_periods"]
    coords = period_facts(opts, evidence.endpoints["a"])
    key, = coords["FY2019"][0].rows
    evidence.observations[key] = evidence.observations[key].model_copy(update=edit)
    with pytest.raises(ValueError, match="displayed period row"):
        validate_plan(ExhibitPlan.model_validate(plan), source, opts, coords, evidence.observations, [])


def test_cannot_mix_old_and_new_choices_or_use_a_typed_choice_to_restore_an_old_movement():
    source, catalog, evidence, plan, _ = scoped(descriptive())
    opts = catalog["driver_periods"]
    coords = period_facts(opts, evidence.endpoints["a"])
    plan["drivers"] += descriptive("FY2019")[3]["drivers"]
    for wrong in [plan, scoped(sample())[3]]:
        with pytest.raises(ValidationError):
            validate_plan(ExhibitPlan.model_validate(wrong), source, opts, coords, evidence.observations, [])


def test_a_replaced_menu_is_detected_even_if_the_model_only_chose_background():
    case = scoped(descriptive())
    source, catalog, evidence, plan, _ = case
    issued = menu(case)
    opts = catalog["driver_periods"]
    opts["comparisons"].pop()
    coords = period_facts(opts, evidence.endpoints["a"])
    with pytest.raises(ValueError, match="menu changed"):
        validate_plan(ExhibitPlan.model_validate(plan), source, opts, coords, evidence.observations, [],
                      issued=issued)


def test_many_options_do_not_grow_the_native_schema_or_lose_any_row_groups():
    from tests.test_native_schema_limits import sample as many
    catalog = many(20)
    schema = plan_schema(list(catalog), fresh=True).wire_schema()
    entries = 0
    for ref, finding in catalog.items():
        options = finding["driver_periods"]
        endpoints = {period: [(ref+period,)] for period in options["single_periods"]}
        endpoints.update({period: [tuple(ref+p for p in period.split(" to "))]
                          for period in options["comparisons"]})
        issued = PeriodCatalog.build(options, period_facts(options, endpoints))
        assert len(issued.packet()) == len(endpoints) + 1
        assert all(issued.select(choice) == item == issued.select(item.label)
                   for choice, item in issued.by_selection.items())
        entries += len(issued.packet())
    assert entries > 1000
    assert schema == plan_schema(list(catalog), fresh=True).wire_schema()
