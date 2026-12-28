"""Keep verified submissions through a bounded, finding-specific correction."""
from copy import deepcopy
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.exhibit_author import ExhibitRejection, planned_exhibits
from adaptive_document_agent.services.llm.gateway import LLMGateway
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_paths import component
from tests.test_exhibit_plan import sample
from tests.test_exhibit_scopes import packet


def selection(case, *replies):
    source, catalog, evidence, _, _ = case
    evidence.entries["b"] = dict(insight=dict(id="other"))
    evidence.endpoints["b"] = evidence.endpoints["a"]
    gateway = strict_gateway(*replies)
    gateway.settings.stop_on_first_error = False
    findings = {"a": catalog, "b": catalog}
    payload = dict(findings=findings, original_passages={k: q.text for k, q in source.items()})
    return gateway, list(findings), {}, findings, source, evidence, payload, (), ()


@pytest.mark.parametrize('strict', [False, True])
def test_reviewed_facts_have_separate_owners_and_a_complete_source_index(strict):
    case = component()
    plan, copy = case[3:]
    plan['drivers'] = []
    del copy['driver_1']
    drafts = [dict(a=plan,b=plan)] if strict else [dict(a=plan),dict(b=plan)]
    args = selection(case, *drafts, dict(a=copy,b=copy))
    llm = args[0]
    llm.settings.stop_on_first_error = strict
    payload = args[6]
    payload['owners'] = {k:dict(finding=v, issue='Recheck ' + k) for k,v in payload.pop('findings').items()}
    note = dict(page=1, sentence="The figures exclude fees.")
    payload['owners']['b']['retained_disclosures'] = [note]
    # Keep the mock client local. Only the authoring policy sees the funded route.
    from types import SimpleNamespace
    wrapper = SimpleNamespace(settings=SimpleNamespace(stop_on_first_error=strict, sponsored=True),
        routes_targeted_reviews=True, supports_strict_schema=lambda stage: True,
        generate_structured=llm.generate_structured, replays_responses=False)
    with patch.object(llm, 'supports_strict_schema', return_value=True):
        result = planned_exhibits(wrapper, *args[1:])
    assert [p.finding for p in result.pages] == ['a','b']
    assert [r['operation'] for r in llm.usage] == ['SelectedExhibitFacts']*len(drafts)+['ReviewedExhibitWording']
    for call, expected in zip(llm.client.calls[:-1], drafts, strict=True):
        body = packet(call)
        assert set(body['owners']) == set(expected) == set(body['table_contrasts'])
        assert body['original_passages'] == payload['original_passages']
    writing = packet(llm.client.calls[-1])
    assert set(writing) == {'a','b'}
    assert 'retained_disclosures' not in writing['a']
    assert writing['b']['retained_disclosures'] == [note]


@pytest.mark.parametrize("native", [True, False])
def test_repeated_component_rewrites_only_the_rejected_wording(native):
    case = component()
    plan, copy = case[3:]
    plan["drivers"] = []
    del copy["driver_1"]
    wrong = deepcopy(copy)
    wrong["qualification"]["wording"]["body"] = (
        "Total funding includes project grants, but project grants alone do not establish eligibility.")
    args = selection(case, dict(a=plan, b=plan), dict(a=copy, b=wrong), dict(b=copy))
    gateway = args[0]
    with (patch.object(LLMGateway, "replays_responses", False),
          patch.object(gateway, "supports_strict_schema", return_value=native)):
        with pytest.raises(ExhibitRejection, match="found 2") as rejected:
            planned_exhibits(*args)
        with pytest.raises(ValueError, match="same ordered selection"):
            planned_exhibits(gateway, ["b", "a"], *args[2:], correction=rejected.value)
        result = planned_exhibits(*args, correction=rejected.value)
    assert [p.finding for p in result.pages] == ["a", "b"]
    assert all(p.authorship.plan.model_dump() == plan and p.authorship.wording == copy for p in result.pages)
    assert len(gateway.client.calls) == 3
    assert [r["operation"] for r in gateway.usage] == [
        "SelectedExhibitFacts", "SelectedExhibitWording", "SelectedExhibitWording"]
    if native:
        correction = packet(gateway.client.calls[-1])
        assert list(correction) == ["b"]
        assert correction["b"]["rejected_wording"] == wrong
        assert correction["b"]["facts"] == packet(gateway.client.calls[1])["b"]["facts"]
    assert args[5].result.validation_warnings[-1].code == "exhibit_wording_validation_failed"


@pytest.mark.parametrize("changed_source", [True, False])
def test_repair_requests_only_failed_facts_but_revalidates_every_submission(changed_source):
    case = sample()
    plan, copy = case[3:]
    wrong = deepcopy(plan)
    wrong["drivers"][0]["movement"]["direction"] = "decrease"
    args = selection(case, dict(a=plan, b=wrong), dict(b=plan), dict(a=copy, b=copy))
    gateway = args[0]
    with pytest.raises(ExhibitRejection) as rejected:
        planned_exhibits(*args)
    assert list(rejected.value.problems) == ["b"]
    if changed_source:
        rows = args[5].observations
        row = list(rows.values())[1]
        rows[row.id] = row.model_copy(update=dict(value=row.value + 200000))
        with pytest.raises(ExhibitRejection, match="amount") as again:
            planned_exhibits(*args, correction=rejected.value)
        assert set(again.value.problems) == {"a", "b"}
        assert len(gateway.client.calls) == 2
    else:
        result = planned_exhibits(*args, correction=rejected.value)
        assert [p.finding for p in result.pages] == ["a", "b"]
        assert len(gateway.client.calls) == 3
        assert all(p.authorship.plan.model_dump() == plan for p in result.pages)
    assert "rejected_plan" in str(gateway.client.calls[1])
    assert "correction" not in args[6]
