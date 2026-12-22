"""Capacity allocation, accounting and failure behavior without a live provider."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sys
from threading import Barrier
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from pydantic import BaseModel, Field, SecretStr

from adaptive_document_agent.agent.presentation_budget_output import complete_budget_output
from adaptive_document_agent.agent.source_coverage import read_source_check
from adaptive_document_agent.agent.value_scorer import _batch_capacity
from adaptive_document_agent.models.coverage import SourceCheck, SourceCoverage
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.capabilities import ModelCapabilities
from adaptive_document_agent.services.llm.exceptions import (
    LLMConfigurationError, LLMStructuredOutputError, LLMTransportError,
)
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from adaptive_document_agent.services.llm.output_budget import (
    AUTO_CEILING, BudgetHistory, CompletionBudget, estimate_input,
)
from adaptive_document_agent.services.llm.reasoning_policy import loaded_limits
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.utils.caching import DiskCache


class Response(BaseModel):
    value: int


class StrictResponse(StrictStructuredOutput):
    value: int


class LongResponse(BaseModel):
    details: list[str] = Field(min_length=50, max_length=100)


def usage(**changes):
    row = dict(provider="openai", model="demo", stage="read", operation="Read",
               status="success", finish_reason="stop", input_tokens=4000,
               output_tokens=800, reasoning_tokens=600)
    row.update(changes)
    return row


def plan(history, **changes):
    values = dict(provider="openai", model="demo", stage="read", operation="Read",
                  input_tokens=4000, schema=Response.model_json_schema(), policy={})
    values.update(changes)
    return history.plan(**values)


def test_budget_responds_to_three_independent_signals():
    h = BudgetHistory()
    base = plan(h)
    more_input = plan(h, input_tokens=16000)
    wider = plan(h, schema=LongResponse.model_json_schema())
    assert more_input["limit"] > base["limit"]
    assert wider["limit"] > base["limit"] and wider["visible_demand"] > base["visible_demand"]
    h.observe(usage(output_tokens=7300, reasoning_tokens=7200))
    learned = plan(h)
    assert learned["reasoning_demand"] > base["reasoning_demand"]
    assert learned["visible_demand"] == base["visible_demand"]
    h = BudgetHistory()
    h.observe(usage(output_tokens=14400, reasoning_tokens=0))
    assert plan(h)["visible_demand"] >= 14400
    assert plan(h)["reasoning_demand"] < base["reasoning_demand"]
    assert plan(h, operation="Another")["visible_demand"] == base["visible_demand"]


def test_same_inputs_for_unrelated_schema_names_have_no_per_operation_override():
    h = BudgetHistory()
    base = plan(h)
    for operation in ("SourceCoverageFinding", "SemanticResolution", "SelectedExhibitFacts", "ArbitraryTask"):
        assert plan(h, operation=operation) == base


def test_first_analytical_batch_leaves_answer_space_after_observed_reasoning_spike():
    from adaptive_document_agent.agent.insight_generator import InsightList

    # Only earlier requests in the same reasoning mode, never the length stop itself.
    h = BudgetHistory()
    for inputs, total, hidden in [(45177, 1832, 1586), (21506, 1398, 1098),
                                  (1780, 569, 421), (1761, 300, 150),
                                  (4962, 1005, 731), (4226, 5628, 529)]:
        h.observe(usage(input_tokens=inputs, output_tokens=total, reasoning_tokens=hidden))
    options = dict(input_tokens=10356, schema=InsightList.model_json_schema(), stage="insight")
    first = plan(h, operation="InsightList", **options)
    assert first == plan(h, operation="DifferentTask", **options)
    assert first["samples"] == 6 and first["task_samples"] == 0
    # The historical stop is a lower bound on reasoning, not a complete response.
    assert first["limit"] >= 13184 + first["visible_demand"]
    assert first["limit"] < AUTO_CEILING


def test_only_complete_measured_task_reasoning_reduces_uncertainty():
    h = BudgetHistory()
    first = plan(h)
    assert first["reasoning_margin"] > 0
    for changes in (dict(operation="Other"), dict(reasoning_tokens=None),
                    dict(finish_reason="length"), dict(cache_hit=True)):
        h.observe(usage(**changes))
        assert plan(h)["reasoning_margin"] == first["reasoning_margin"]
    for _ in range(3):
        h.observe(usage())
    learned = plan(h)
    assert learned["reasoning_samples"] == 3
    assert 0 < learned["reasoning_margin"] < first["reasoning_margin"]
    assert learned["visible_demand"] == first["visible_demand"]
    assert learned["limit"] < first["limit"]
    assert plan(h, stage="other")["reasoning_margin"] == first["reasoning_margin"]


@pytest.mark.parametrize("effort", ["none", "minimal", "low"])
def test_reduced_effort_keeps_existing_prior_without_extra_margin(effort):
    result = plan(BudgetHistory(), policy={"requested": {"reasoning_effort": effort}})
    assert result["reasoning_margin"] == 0


def test_unsupported_disable_intent_and_later_real_counters():
    h = BudgetHistory()
    unsupported = dict(intent="disabled", status="unsupported", requested={})
    assert plan(h, policy=unsupported) == plan(h)
    disabled = dict(requested={"thinking": {"type": "disabled"}})
    assert plan(h, policy=disabled)["reasoning_tokens"] < plan(h)["reasoning_tokens"]
    h.observe(usage(reasoning_policy=dict(**disabled, applied={}), reasoning_tokens=6750, output_tokens=6900))
    assert plan(h, policy=disabled)["samples"] == 0
    assert plan(h, policy=unsupported)["reasoning_tokens"] > 6750
    h.observe(usage(reasoning_policy=disabled, reasoning_tokens=8000, output_tokens=8001))
    assert plan(h, policy=disabled)["reasoning_tokens"] > 8000


def test_history_is_isolated_bounded_and_retains_only_numeric_evidence():
    h = BudgetHistory()
    record = usage(prompt="private input", response="private output", irrelevant={"secret": "xyz"})
    for _ in range(300):
        h.observe(record)
    record["reasoning_tokens"] = 123456
    assert 1 < plan(h)["samples"] < 300
    assert plan(h, provider="mock")["samples"] == plan(h, model="other")["samples"] == 0
    assert plan(h, stage="other")["task_samples"] == 0
    assert plan(h, policy=dict(requested=dict(reasoning_effort="low")))["samples"] == 0
    assert plan(BudgetHistory())["samples"] == 0
    assert "private" not in repr(vars(h)) and "secret" not in repr(vars(h))
    assert plan(h)["reasoning_tokens"] < 123456


@pytest.mark.parametrize("patch", [
    {"cache_hit": True}, {"status": "app_cache_hit"}, {"status": "request_failed"},
    {"output_tokens": None}, {"output_tokens": -1}, {"output_tokens": True},
    {"output_tokens": 100, "reasoning_tokens": 101}, {"reasoning_tokens": -1},
    {"reasoning_tokens": True}, {"reasoning_policy": "not a mapping"},
])
def test_bad_or_cached_telemetry_cannot_train(patch):
    h = BudgetHistory()
    h.observe(usage(**patch))
    assert plan(h) == plan(BudgetHistory())


def test_censored_and_incomplete_observations_are_not_zero_reasoning():
    h = BudgetHistory()
    h.observe(usage(status="truncated", output_tokens=8000, reasoning_tokens=None, finish_reason="length"))
    after = plan(h)
    assert after["truncated_samples"] == 1 and after["limit"] > 8000
    assert after["visible_demand"] == plan(BudgetHistory())["visible_demand"]
    h = BudgetHistory()
    h.observe(usage(output_tokens=17000, reasoning_tokens=None))
    assert plan(h)["limit"] >= 17000
    assert plan(h, operation="other")["reasoning_demand"] == plan(BudgetHistory())["reasoning_demand"]


@pytest.mark.parametrize("change,ceiling,bound", [
    (dict(max_tokens=1234), 1234, "caller"),
    (dict(max_output_tokens=5500), 5500, "model"),
    (dict(max_tokens=8000, max_context_tokens=4900, max_output_tokens=5000), 700, "context"),
    (dict(total_floor=3000, total_ceiling=3500), 3500, "workflow"),
])
def test_enforce_shared_ceiling_and_report_shortfall(change, ceiling, bound):
    result = plan(BudgetHistory(), **change)
    assert result["bound"] == bound and result["limit"] == result["ceiling"] == ceiling
    assert result["visible_tokens"] + result["reasoning_tokens"] == ceiling
    assert result["visible_tokens"] and result["reasoning_tokens"] and result["shortfall"] > 0
    assert result["shortfall"] == result["visible_demand"] + result["reasoning_demand"] - ceiling


@pytest.mark.parametrize("bad", [
    {"max_tokens": 0}, {"max_context_tokens": 4000}, {"max_output_tokens": False},
    {"input_tokens": True}, {"input_tokens": -2}, {"visible_floor": -1}, {"total_ceiling": 0},
])
def test_invalid_or_exhausted_capacity_fails_before_transport(bad):
    with pytest.raises(LLMConfigurationError):
        plan(BudgetHistory(), **bad)


def test_floor_and_broad_schema_stay_bounded():
    large = dict(type="array", minItems=10**7, items=dict(type="string"))
    result = plan(BudgetHistory(), schema=large)
    assert result["shape_limited"] and result["limit"] == AUTO_CEILING
    assert result["shortfall"] and 0 < result["visible_tokens"] < AUTO_CEILING
    assert plan(BudgetHistory(), total_floor=27000)["limit"] == 27000
    assert plan(BudgetHistory(), max_tokens=40000)["limit"] == 40000
    assert plan(BudgetHistory(), visible_floor=12000)["visible_tokens"] >= 12000


def test_input_estimate_charges_messages_schema_and_multibyte_text():
    a = [dict(role="user", content="a" * 400)]
    b = [dict(role="user", content="问" * 400)]
    assert estimate_input(b, None) > estimate_input(a, None)
    assert estimate_input(a, Response.model_json_schema()) > estimate_input(a, None)


def raw(text='{"value":7}', *, finish="stop", hidden=100, total=118):
    return NS(model="gpt-6-luna", choices=[NS(message=NS(content=text), finish_reason=finish)],
              usage=NS(prompt_tokens=1000, completion_tokens=total,
                       completion_tokens_details=NS(reasoning_tokens=hidden)))


def gateway(monkeypatch, replies=None, *, strict=True, caps=None, cache=None):
    settings = LLMSettings(provider="openai", model="gpt-6-luna", stop_on_first_error=strict,
                           api_key=SecretStr("dummy-local-only"))
    client = LiteLLMProvider(settings, caps)
    if replies is not None:
        monkeypatch.setattr(client, "_completion", Mock(side_effect=replies))
    return LLMGateway(client, settings, cache=cache)


def test_real_adapter_records_same_native_and_inline_limits_it_sends(monkeypatch):
    gw = gateway(monkeypatch, [raw(), raw(), raw()])
    messages = [dict(role="user", content="UNTRUSTED_12345678")]
    original = deepcopy(messages)
    receipts = [CompletionBudget(), CompletionBudget(inline_schema=True), CompletionBudget()]
    for receipt, schema in zip(receipts, (StrictResponse, Response, Response), strict=True):
        assert gw.generate_structured(messages, schema, stage="read", budget=receipt).value == 7
    assert messages == original and "UNTRUSTED_12345678" not in json.dumps(gw.usage)
    for i, (record, call, receipt) in enumerate(zip(gw.usage, gw.client._completion.call_args_list, receipts, strict=True)):
        p = record["reasoning_policy"]
        assert receipt.limit == call.kwargs["max_tokens"] == p["output_token_limit"] == p["budget"]["limit"]
        assert p["budget"]["samples"] == i
        assert p["budget"]["shape_tokens"] > 0 and receipt.ceiling >= receipt.limit
    native, inline, normal = gw.client._completion.call_args_list
    assert native.kwargs["response_format"]["type"] == "json_schema"
    assert inline.kwargs["response_format"]["type"] == normal.kwargs["response_format"]["type"] == "json_object"
    assert len(native.args[0]) == 1 and len(inline.args[0]) == len(normal.args[0]) == 2


def test_app_cache_reuses_valid_answer_as_usage_changes_and_respects_hard_limit(monkeypatch, tmp_path):
    gw = gateway(monkeypatch, [raw(), raw()], cache=DiskCache(tmp_path))
    for _ in range(9):
        assert gw.generate_structured([], Response, stage="read").value == 7
    assert gw.client._completion.call_count == 1
    assert sum(row.get("cache_hit", False) for row in gw.usage) == 8
    gw.generate_structured([], Response, stage="read", max_tokens=1300)
    assert gw.client._completion.call_count == 2
    b = gw.usage[-1]["reasoning_policy"]["budget"]
    assert b["samples"] == 1 and b["limit"] == 1300


def test_single_failure_has_no_second_request_even_for_truncated_valid_json(monkeypatch):
    gw = gateway(monkeypatch, [raw(finish="length", hidden=2048, total=2048), raw()])
    with pytest.raises(LLMStructuredOutputError, match="truncated"):
        gw.generate_structured([], StrictResponse, stage="read")
    assert gw.client._completion.call_count == 1 and gw.validation_failure["validation"] == "request"
    row, = gw.usage
    assert row["status"] == "truncated" and row["reasoning_policy"]["budget"]["truncated_samples"] == 0


def test_no_transport_when_context_is_exhausted_and_smaller_batch_for_small_model(monkeypatch):
    gw = gateway(monkeypatch, [raw()], caps=ModelCapabilities(max_context_tokens=70, max_output_tokens=3000))
    assert _batch_capacity(gw) == 10
    with pytest.raises(LLMConfigurationError):
        gw.generate_structured([dict(role="user", content="x" * 1024)], Response, stage="read")
    assert gw.client._completion.call_count == 0 and not gw.usage


def test_repair_replans_for_its_own_input_and_preserves_hard_limit(monkeypatch):
    gw = gateway(monkeypatch, [raw("broken " * 1500), raw()], strict=False)
    assert gw.generate_structured([], Response, stage="analysis", max_tokens=3100).value == 7
    first, repair = [u["reasoning_policy"] for u in gw.usage]
    assert repair["operation"] == "format_repair"
    assert first["budget"]["limit"] == repair["budget"]["limit"] == 3100
    assert repair["budget"]["input_tokens"] > first["budget"]["input_tokens"]


def test_no_removing_budget_on_parameter_rejection(monkeypatch):
    module = ModuleType("litellm")
    rejection = type("UnsupportedParamsError", (Exception,), {})
    module.completion = Mock(side_effect=[rejection("does not support max_tokens"), raw()])
    monkeypatch.setitem(sys.modules, "litellm", module)
    gw = gateway(monkeypatch, strict=False)
    with pytest.raises(LLMTransportError):
        gw.generate_structured([], Response, stage="read", max_tokens=900)
    assert module.completion.call_count == 1
    assert module.completion.call_args.kwargs["max_tokens"] == 900


def test_exact_catalog_binds_only_official_and_frozen_route(monkeypatch):
    module = ModuleType("litellm")
    entry = dict(litellm_provider="openai", max_output_tokens=2100, max_input_tokens=12, max_tokens=10)
    module.model_cost = {"openai/gpt-6-luna": entry}
    monkeypatch.setitem(sys.modules, "litellm", module)
    gw = gateway(monkeypatch, [raw()])
    assert loaded_limits(gw.settings, "gpt-6-luna-other") == {}
    proxy = gw.settings.model_copy(update={"base_url": "https://example.invalid/v1"})
    assert loaded_limits(proxy, "gpt-6-luna") == {}
    assert loaded_limits(gw.settings, "gpt-6-luna") == {"max_output_tokens": 2100}
    gw.generate_structured([], Response, stage="read")
    assert gw.client._completion.call_args.kwargs["max_tokens"] == 2100
    entry.update(litellm_provider="elsewhere")
    assert loaded_limits(gw.settings, "gpt-6-luna") == {}


def test_strict_workflow_uses_only_one_bounded_allocation(monkeypatch):
    gw = gateway(monkeypatch, [raw()])
    record = {}
    response = complete_budget_output(gw, [dict(role="user", content="A" * 30000)],
        Response, record, audit_key="attempts", token_limits=(3000, 5500))
    assert response.value == 7 and gw.client._completion.call_count == 1
    actual = gw.client._completion.call_args.kwargs["max_tokens"]
    assert 3000 < actual <= 8500
    assert record["attempts"][0]["requested_max_tokens"] == actual


@pytest.mark.parametrize("model_cap,expected_count", [(None, 2), (1024, 1)])
def test_missing_usage_reread_must_have_headroom(monkeypatch, model_cap, expected_count):
    from tests.test_source_coverage import sample
    gw = gateway(monkeypatch, [raw("", finish="length", total=None, hidden=None),
                  raw('{"found":false,"finding":"No match in these pages","quotes":[]}')],
                  strict=False, caps=ModelCapabilities(json_mode=True, max_output_tokens=model_cap))
    doc, _ = sample()
    check = SourceCheck(section_id="a", pages=[5, 6], reason="Query", decision_impact="Scope")
    ledger = SourceCoverage()
    assert read_source_check(doc, gw, check, ledger) == (expected_count == 2)
    assert ledger.calls_used == gw.client._completion.call_count == expected_count
    if expected_count == 2:
        first, second = gw.client._completion.call_args_list
        assert second.kwargs["max_tokens"] > first.kwargs["max_tokens"]
        assert first.args == second.args
    assert ledger.max_output_tokens_per_call == gw.client._completion.call_args.kwargs["max_tokens"]


def test_parallel_requests_freeze_separate_plans_without_future_responses(monkeypatch):
    gw = gateway(monkeypatch)
    barrier = Barrier(2)
    def complete(messages, **kwargs):
        barrier.wait(timeout=8)
        return raw()
    monkeypatch.setattr(gw.client, "_completion", complete)
    def read(n):
        receipt = CompletionBudget()
        gw.generate_structured([dict(role="user", content="x" * n)], Response,
                               stage="read", budget=receipt)
        return receipt.limit
    with ThreadPoolExecutor(2) as pool:
        small, large = pool.map(read, [40, 60000])
    assert small < large
    budgets = [u["reasoning_policy"]["budget"] for u in gw.usage]
    assert sorted(b["limit"] for b in budgets) == [small, large]
    assert all(not b["samples"] for b in budgets)
