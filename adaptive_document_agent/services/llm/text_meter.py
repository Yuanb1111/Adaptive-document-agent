"""Reserve and settle one physical request using the provider's wire counters."""
import json

from .document_budget import BudgetStop, LUNA, RATES, Usage, WINDOW


def reserve_text(ledger, run, seq, arm, stage, operation, payload, *, protected=0, essential=True,
                 packet_bytes=55_000):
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
        if not 0 < packet_bytes <= 200_000 or raw > packet_bytes or len(payload["messages"]) > 12:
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
