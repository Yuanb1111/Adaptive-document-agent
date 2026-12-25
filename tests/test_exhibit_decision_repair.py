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
