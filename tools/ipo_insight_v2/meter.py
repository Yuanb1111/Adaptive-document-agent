"""Experimental billing guard around the transport already used by LLMGateway.

It does not originate requests, hold credentials, or change message contents.
"""
from __future__ import annotations

import json
from pathlib import Path
from .budget import BudgetStop, Ledger, LUNA, RATES, Usage, WINDOW


def account(directory, document):
    return Ledger(Path(directory) / "budget.sqlite", document)


def write_report(ledger, path):
    result = ledger.report()
    Path(path).write_text(json.dumps(result, indent=2), encoding="utf8")
    return result


def import_baseline(directory, runs):
    """Reconcile audited, pre-ledger cold runs with their per-request counters."""
    def load(path):
        return json.loads(path.read_bytes())

    ledger = None
    for folder in runs:
        proof = load(folder / "verification.json")
        summary = proof["live"]
        policy = summary["policy"]
        document = policy["document_sha256"]
        if ledger is None:
            ledger = account(directory, document)
        if document != ledger.document or summary["retries"] or policy["model"] != LUNA:
            raise BudgetStop("Baseline does not match this comparison")
        usage = load(folder / "live" / "llm_usage.json")
        sent = [json.loads(x) for x in (folder / "live" / "transmissions.jsonl").read_text("utf8").splitlines()]
        if len(usage) != summary["requests"] or len(sent) != len(usage):
            raise BudgetStop("Incomplete historical transmission log")
        items = []
        for i, (item, wire) in enumerate(zip(usage, sent, strict=True), 1):
            if (item["resolved_model"] != LUNA or wire["request"] != i or wire["model"] != LUNA
                    or item["service_tier"] != "default" or wire["endpoint"] != "/v1/chat/completions"
                    or item["total_tokens"] != item["input_tokens"] + item["output_tokens"]):
                raise BudgetStop("Unverified historical usage")
            items.append((folder.name, i, item["stage"], item["operation"],
                          Usage(item["input_tokens"], item["output_tokens"], item["cached_input_tokens"])))
        ledger.import_observed(items)
    if ledger is None:
        raise BudgetStop("Missing prior receipts")
    return write_report(ledger, Path(directory) / "budget.json")


def reserve_text(ledger, run, seq, arm, stage, operation, payload, *, protected=0, essential=True):
    """Only plain, nonstreamed text, one response, default retention and Standard pricing."""
    model = payload.get("model")
    if (model not in RATES or payload.get("service_tier") not in (None, "default")
            or payload.get("stream") or payload.get("n", 1) != 1
            or any(payload.get(k) for k in ("tools", "functions", "web_search_options", "audio",
                                            "prediction", "prompt_cache_options", "prompt_cache_retention"))
            or not payload.get("messages") or any(type(m.get("content")) is not str for m in payload["messages"])):
        raise BudgetStop("Unpriced payload or tier")
    limit = payload.get("max_completion_tokens", payload.get("max_tokens"))
    if type(limit) is not int or not 0 < limit <= 128000:
        raise BudgetStop("Missing or invalid generation cap")
    # Cold baseline uses the full context bound. For the small escalation packets
    # reserve at least the entire short-context bracket, including schema and framing.
    bound = WINDOW
    if model != LUNA:
        raw = len(json.dumps(payload, ensure_ascii=False).encode("utf8"))
        if raw > 55000 or len(payload["messages"]) > 12:
            raise BudgetStop("Supply a compact evidence packet, not the entire document")
        bound = 272000
    return ledger.reserve(run, seq, arm, stage, operation, model, bound, limit,
                          protected=protected, essential=essential)


def reconcile_response(ledger, run, seq, reply):
    """A missing or inconsistent response never frees money for another call."""
    if reply.get("service_tier") not in (None, "default"):
        raise BudgetStop("Unconfirmed service tier")
    counters = reply.get("usage") or {}
    details = counters.get("prompt_tokens_details") or {}
    inputs = counters.get("prompt_tokens")
    outputs = counters.get("completion_tokens")
    if type(inputs) is not int or type(outputs) is not int or counters.get("total_tokens") != inputs + outputs:
        raise BudgetStop("Provider omitted verifiable token counters")
    usage = Usage(inputs, outputs, details.get("cached_tokens") or 0, details.get("cache_write_tokens"))
    ledger.settle(run, seq, usage)
    return usage
