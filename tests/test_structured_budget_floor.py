"""Automatic one-attempt allocations must survive a run of cheap answers."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.insight_generator import InsightList
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.output_budget import AUTO_CEILING, BudgetHistory, CompletionBudget
from adaptive_document_agent.utils.caching import DiskCache
from tests.test_output_budget import LongResponse, Response, StrictResponse, gateway, plan, raw, usage


def inexpensive_history(count=5, policy=None):
    history = BudgetHistory()
    for _ in range(count):
        history.observe(usage(output_tokens=160, reasoning_tokens=50, reasoning_policy=policy or {}))
    return history


def test_five_earlier_completions_cannot_consume_the_next_batches_safety_margin():
    # Anonymous counters only, in order. The sixth response is held out.
    previous = [(10568, 2498, 1812), (7352, 2481, 1764), (7625, 2080, 1563),
                (10118, 1355, 886), (10087, 3379, 2671)]
    history = BudgetHistory()
    for inputs, total, reasoning in previous:
        history.observe(usage(input_tokens=inputs, output_tokens=total, reasoning_tokens=reasoning))
    options = dict(input_tokens=10625, schema=InsightList.model_json_schema())
    ordinary = plan(history, **options)
    protected = plan(history, **options, stop_on_first_error=True)
    cold = plan(BudgetHistory(), **options)
    assert protected["truncated_samples"] == 0 and protected["reasoning_samples"] == len(previous)
    assert protected["visible_demand"] == ordinary["visible_demand"] == cold["visible_demand"]
    assert protected["reasoning_floor"] == cold["reasoning_demand"]
    assert protected["limit"] == cold["limit"] < AUTO_CEILING
    # All known output was reasoning. The needed completion length is unknown.
    assert ordinary["limit"] < 14208 + ordinary["visible_demand"] <= protected["limit"]


@pytest.mark.parametrize("policy", [
    {}, {"intent": "disabled", "status": "unsupported", "requested": {}},
    {"requested": {"thinking": {"type": "enabled"}}},
    *({"requested": {"reasoning_effort": mode}} for mode in ("medium", "high", "xhigh", "max")),
])
@pytest.mark.parametrize("count", [1, 5, 256])
def test_protected_capacity_recomputes_the_current_cold_estimate(policy, count):
    history = inexpensive_history(count, policy)
    for inputs, schema in [(137, Response), (9000, Response), (9000, LongResponse)]:
        opts = dict(input_tokens=inputs, schema=schema.model_json_schema(), policy=policy)
        cold = plan(BudgetHistory(), **opts)
        observed = plan(history, **opts, stop_on_first_error=True)
        assert observed["reasoning_floor"] == cold["reasoning_demand"]
        assert observed["reasoning_demand"] >= observed["reasoning_floor"]
        assert observed["limit"] >= cold["limit"]
        assert observed["reasoning_margin"] < cold["reasoning_margin"]
        assert observed["limit"] % 128 == 0


@pytest.mark.parametrize("options", [
    {"max_tokens": 900}, {"max_tokens": 48000}, {"schema": None},
    {"policy": {"requested": {"thinking": {"type": "disabled"}}}},
    *({"policy": {"requested": {"reasoning_effort": mode}}} for mode in ("none", "minimal", "low")),
])
def test_explicit_caps_reduced_effort_and_unstructured_plans_are_unchanged(options):
    h = inexpensive_history(policy=options.get("policy"))
    expected = plan(h, **options)
    assert expected["reasoning_floor"] == 0
    assert plan(h, **options, stop_on_first_error=True) == expected


@pytest.mark.parametrize("status,finish,hidden", [
    ("success", "stop", 16000), ("truncated", "length", 16000), ("truncated", "length", None),
])
def test_measured_demand_and_truncation_can_raise_the_cold_floor(status, finish, hidden):
    h = inexpensive_history()
    h.observe(usage(output_tokens=16100, reasoning_tokens=hidden, status=status, finish_reason=finish))
    protected = plan(h, stop_on_first_error=True)
    assert protected["reasoning_demand"] > protected["reasoning_floor"]
    assert protected["limit"] == plan(h)["limit"]
    assert protected["truncated_samples"] == int(finish == "length")


@pytest.mark.parametrize("options,bound", [
    ({"max_context_tokens": 8000}, "context"), ({"max_output_tokens": 4000}, "model"),
    ({"total_ceiling": 5000}, "workflow"), ({"input_tokens": 150000}, "automatic"),
])
def test_clipping_reports_the_unsatisfied_reserve_without_bypassing_caps(options, bound):
    result = plan(inexpensive_history(), stop_on_first_error=True, **options)
    assert result["bound"] == bound and result["limit"] == result["ceiling"]
    assert result["limit"] == result["reasoning_tokens"] + result["visible_tokens"]
    assert result["shortfall"] == result["reasoning_floor"] + result["visible_demand"] - result["limit"] > 0


def test_a_smaller_request_does_not_inherit_the_previous_large_allocation():
    h = inexpensive_history()
    large = plan(h, input_tokens=11000, stop_on_first_error=True)
    small = plan(h, input_tokens=900, stop_on_first_error=True, visible_floor=5000)
    assert small["reasoning_floor"] < large["reasoning_floor"]
    assert small["visible_tokens"] >= 5000
    assert small["limit"] < large["limit"] < AUTO_CEILING
    assert plan(h, stop_on_first_error=True, total_floor=25000)["limit"] == 25000


@pytest.mark.parametrize("schema,inline", [(StrictResponse, False), (Response, False), (Response, True)])
def test_gateway_sends_and_records_protected_plan_before_a_length_stop(monkeypatch, schema, inline):
    gw = gateway(monkeypatch, [raw() for _ in range(5)] + [raw("", finish="length", hidden=14208, total=14208)])
    messages = [dict(role="user", content="x" * 31000)]
    original = deepcopy(messages)
    for _ in range(5):
        gw.generate_structured(messages, schema, stage="read", budget=CompletionBudget(inline_schema=inline))
    receipt = CompletionBudget(inline_schema=inline)
    with pytest.raises(LLMStructuredOutputError, match="truncated"):
        gw.generate_structured(messages, schema, stage="read", budget=receipt)
    assert len(gw.usage) == gw.client._completion.call_count == 6
    assert messages == original and gw.usage[-1]["status"] == "truncated"
    plan_at_send = gw.usage[-1]["reasoning_policy"]["budget"]
    assert plan_at_send["reasoning_samples"] == 5 and plan_at_send["truncated_samples"] == 0
    assert receipt.limit == gw.client._completion.call_args.kwargs["max_tokens"] == plan_at_send["limit"]
    assert plan_at_send["reasoning_tokens"] >= plan_at_send["reasoning_floor"] > 14208
    assert plan_at_send["visible_tokens"] >= plan_at_send["visible_demand"]


def test_cached_answer_identity_uses_the_contract_and_excludes_learned_usage(monkeypatch, tmp_path):
    cache = DiskCache(tmp_path)
    ordinary = gateway(monkeypatch, [raw()], strict=False, cache=cache)
    strict = gateway(monkeypatch, [raw('{"value":8}')], cache=cache)
    # Neither request allows text repair. Only the capacity contract differs.
    assert ordinary.generate_structured([], StrictResponse, stage="read").value == 7
    assert strict.generate_structured([], StrictResponse, stage="read").value == 8
    assert strict.generate_structured([], StrictResponse, stage="read").value == 8
    assert strict.usage[-1]["cache_hit"] and strict.client._completion.call_count == 1
