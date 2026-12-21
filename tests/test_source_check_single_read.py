"""One bounded answer plus a separate reading boundary, with page-local evidence."""
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.source_coverage import check_source_scope, read_source_check
from adaptive_document_agent.models.coverage import SourceCheck, SourceCoverage
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_source_coverage import sample, target


def answer(**changes):
    return {**dict(found=True, answer="The activity is conditional.",
                   boundary="The stated condition is limited to this program.", quotes=[dict(ref="p5_q1")]),
            **changes}


def test_single_read_respects_complete_join_budget_and_exact_evidence():
    document, ranges = sample()
    reply = answer(answer="甲" * 700, boundary="乙" * 499)
    gw = strict_gateway(dict(targets=[target()], rationale="Check scope"), reply)
    revised, ledger = check_source_scope(document, ranges, gw)
    check, = ledger.checks
    assert check.status == "checked_found" and len(revised) == 2
    assert len(check.finding) == 1200 and check.finding == reply["answer"] + " " + reply["boundary"]
    assert check.evidence_quotes == {5:[document.pages[4].text]}
    assert check.attempts[0]["reference_response"] == reply
    assert check.attempts[0]["response"]["finding"] == check.finding
    assert ledger.calls_used == len(gw.client.calls) == 2


@pytest.mark.parametrize("reply", [
    answer(answer="A" * 701), answer(boundary="B" * 500), answer(boundary=" "),
    answer(quotes=[]), answer(quotes=[dict(ref="p7_q1")]),
    dict(found=True, finding="A" * 1254, quotes=[dict(ref="p5_q1")]),
])
def test_invalid_first_read_cannot_trigger_repair_or_another_target(reply):
    document, ranges = sample()
    gw = strict_gateway(dict(targets=[target(), target(7,8)], rationale="Check scope"), reply, answer())
    revised, ledger = check_source_scope(document, ranges, gw)
    assert len(gw.client.calls) == ledger.calls_used == 2
    assert revised == ranges and gw.validation_failure
    first, second = ledger.checks
    assert first.status == "failed" and len(first.attempts) == 1
    assert not first.evidence_quotes and first.attempts[0]["status"] == "failed"
    assert second.status == "unchecked" and not second.attempts


def test_one_native_request_with_literal_blocks_and_no_inferred_document_absence():
    settings = LLMSettings(provider="openai", model="gpt-6-luna", stop_on_first_error=True)
    client = LiteLLMProvider(settings)
    gateway = LLMGateway(client, settings, cache_enabled=False)
    doc, _ = sample()
    check = SourceCheck(section_id="conditions", pages=[5,6], reason="Query", decision_impact="Scope")
    ledger = SourceCoverage()

    def fake_completion(messages, **kwargs):
        schema = kwargs["response_format"]["json_schema"]
        assert schema["strict"] and schema["name"] == "SourceCoverageFinding"
        assert 2048 < kwargs["max_tokens"] <= 32768
        limits.append(kwargs["max_tokens"])
        shape = schema["schema"]
        assert shape["properties"]["answer"]["maxLength"] + shape["properties"]["boundary"]["maxLength"] == 1199
        assert shape["$defs"]["BoundSourceReference"]["properties"]["ref"]["enum"] == ["p5_q1", "p6_q1"]
        for item in [shape, *shape["$defs"].values()]:
            assert item["additionalProperties"] is False
            assert set(item["required"]) == item["properties"].keys()
        reply = answer(found=False, answer="No matching records on the selected pages.",
                       boundary="Other pages were outside this check.", quotes=[])
        return NS(choices=[NS(message=NS(content=json.dumps(reply)), finish_reason="stop")], usage=None)

    limits = []
    with patch.object(client, "_completion", fake_completion):
        assert read_source_check(doc, gateway, check, ledger)
    assert check.status == "checked_not_found" and not check.evidence_quotes
    assert not ledger.full_source_review_complete
    assert len(gateway.usage) == ledger.calls_used == 1
    budget = gateway.usage[0]['reasoning_policy']['budget']
    assert budget['reasoning_tokens'] >= 2048 and budget['visible_tokens'] >= budget['shape_tokens'] > 0
    assert budget['limit'] == limits[0] == ledger.max_output_tokens_per_call == check.attempts[0]['max_output_tokens']
