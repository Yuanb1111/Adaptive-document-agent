"""Reserve and settle one physical request using the provider's wire counters."""
import json

from .document_budget import BREAK, BudgetStop, LUNA, RATES, Usage, WINDOW


MAX_PACKET_BYTES = 200_000
# Preserve the framing allowance of the largest eligible reviewer packet.
_FRAMING_ALLOWANCE = BREAK - MAX_PACKET_BYTES


def _input_bound(payload, arm, packet_bytes, wire_bytes):
    """Bound small Standard text requests using the complete outgoing packet."""
    luna = payload["model"] == LUNA
    if luna and wire_bytes is None:
        return WINDOW
    messages = payload["messages"]
    raw = len(json.dumps(payload, ensure_ascii=False).encode("utf8"))
    if wire_bytes is not None:
        if type(wire_bytes) is not int or wire_bytes <= 0:
            raise BudgetStop("Invalid wire size")
        raw = max(raw, wire_bytes)
    compact = 0 < packet_bytes <= MAX_PACKET_BYTES and raw <= packet_bytes and len(messages) <= 12
    if not luna and not compact:
        raise BudgetStop("Supply a compact evidence packet, not the entire document")
    # One token per encoded byte, including all schema, escaping and message
    # fields, plus the same independent framing margin as before. No tokenizer
    # estimate, cache hit, or expected completion length is used for billing.
    if (compact and arm == "B" and wire_bytes is not None and payload.get("service_tier") == "default"
            and all(set(m) == {"role", "content"} and m["role"] in {"system", "developer", "user", "assistant"}
                    for m in messages)):
        return raw + _FRAMING_ALLOWANCE
    return WINDOW if luna else BREAK


def reserve_text(ledger, run, seq, arm, stage, operation, payload, *, protected=0, essential=True,
                 packet_bytes=55_000, wire_bytes=None):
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
    bound = _input_bound(payload, arm, packet_bytes, wire_bytes)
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
