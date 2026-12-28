from types import SimpleNamespace
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.exhibit_decision_repair import repair_decision_copy
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_plan import Authorship
from adaptive_document_agent.agent.retained_page_sources import AuthoredPageErrors
from adaptive_document_agent.services.llm.sponsored import SOL, route
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_plan import sample


@pytest.mark.parametrize("native", [False, True])
def test_rejected_qualification_only_edits_its_own_wording_then_recompiles(native):
    source, catalog, evidence, plan, wording = sample()
    original = Authorship(plan=plan, wording=wording)
    original.wording["qualification"]["wording"]["body"] = "Donations do not establish growth."
    snapshot = original.model_dump()
    failure = AuthoredPageErrors({"x": ["Ambiguous comparison"]}, message_directions={"x": ["growth"]})

    gateway = strict_gateway(dict(f1_qualification=dict(wording=dict(
        body="Donations remain uncertain.", mention="Donations", link="name"), modifiers=[])))
    with patch.object(gateway, "supports_strict_schema", return_value=native):
        revised = repair_decision_copy(gateway, {"f1": "x"}, {"f1": original}, source, [],
                                       {"x": ["Clarify uncertainty."]}, failure)
    messages, = gateway.client.calls
    assert "Unrelated material." not in str(messages)
    assert "Ambiguous comparison" in str(messages)
    assert route("presentation", gateway.usage[0]["operation"]) == SOL
    assert original.model_dump() == snapshot
    page, = revised.pages
    assert page.authorship.plan == original.plan
    assert page.authorship.wording["driver_1"] == original.wording["driver_1"]
    facts = compile_exhibit(page, source, catalog["driver_periods"], evidence.endpoints["a"],
                            observations=evidence.observations, pages=evidence.pages)
    assert facts.limitation.text == "Donations remain uncertain."


def test_repeated_or_unowned_direction_never_changes_the_fact_or_drivers():
    source, _, _, plan, wording = sample()
    author = Authorship(plan=plan, wording=wording)
    author.wording["qualification"]["wording"]["body"] = "Donations do not establish growth or sustained growth."
    for token in ["growth", "decline"]:
        failure = AuthoredPageErrors({"x": ["Ambiguous"]}, message_directions={"x": [token]})
        with pytest.raises(AuthoredPageErrors):
            repair_decision_copy(SimpleNamespace(), {"f1": "x"}, {"f1": author},
                                 source, [], {"x": []}, failure)


@pytest.mark.parametrize("native", [False, True])
def test_only_the_rejected_source_description_is_reworded_and_rebound(native):
    from tests.test_exhibit_scopes import descriptive
    source, catalog, evidence, plan, wording = descriptive()
    original = Authorship(plan=plan, wording=wording)
    original.wording['driver_1']['body'] = 'Describes project grants of USD 300 funded by local donations.'
    rejected = original.project().drivers[0]
    problem = dict(index=0, scope=rejected.scope, description=rejected.text,
                   unbound_quantity_in_description='USD 300')
    failure = AuthoredPageErrors({'x':['Unbound amount']}, source_context_errors={'x':[problem]})
    updated = dict(body='Describes project grants funded by local donations.',
                   mention='project grants', link='name')
    gateway = strict_gateway(dict(f1_driver_1=updated))
    with patch.object(gateway, "supports_strict_schema", return_value=native):
        revised = repair_decision_copy(gateway, {'f1':'x'}, {'f1':original}, source, [],
                                       {'x':['Check funding.']}, failure)
    page, = revised.pages
    assert len(gateway.client.calls) == 1 and 'Unrelated material.' not in str(gateway.client.calls)
    assert 'USD 300' in original.wording['driver_1']['body']
    assert page.authorship.plan == original.plan
    assert page.authorship.wording == {**original.wording, 'driver_1':updated}
    facts = compile_exhibit(page, source, catalog['driver_periods'], evidence.endpoints['a'],
                            observations=evidence.observations, pages=evidence.pages)
    assert facts.drivers[0].scope == rejected.scope
    assert facts.drivers[0].description == updated['body']
    assert route("presentation", gateway.usage[0]["operation"]) == SOL


@pytest.mark.parametrize('change', [dict(index=-1), dict(index=1), dict(scope='invented'),
                                    dict(description='different'), dict(unbound_proof=True),
                                    dict(invalid_scope=True), dict(calendar_binding=True),
                                    dict(unbound_quantity_in_description='')])
def test_numeric_driver_repair_refuses_uncertain_ownership_before_request(change):
    from tests.test_exhibit_scopes import descriptive
    source, _, _, plan, wording = descriptive()
    author = Authorship(plan=plan, wording=wording)
    rejected = author.project().drivers[0]
    problem = dict(index=0, scope=rejected.scope, description=rejected.text, unbound_quantity_in_description='300')
    failure = AuthoredPageErrors({'x':['Rejected']}, source_context_errors={'x':[{**problem, **change}]})
    with pytest.raises(AuthoredPageErrors):
        repair_decision_copy(SimpleNamespace(), {'f1':'x'}, {'f1':author}, source, [], {'x':[]}, failure)
