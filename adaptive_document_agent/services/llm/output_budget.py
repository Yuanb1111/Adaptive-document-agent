"""Request-scoped structured completion planning. No provider calls or saved prompts."""

from collections import deque
from dataclasses import dataclass, field
import json
from math import ceil, hypot, sqrt
from threading import Lock

from .exceptions import LLMConfigurationError
from .output_shape import measure_output

BUDGET_VERSION = "structured-capacity-v3"
# Application guard for automatic allocation, not a claim about a provider's limits.
AUTO_CEILING = 32_768
_WINDOW = 192


@dataclass
class CompletionBudget:
    """One call's optional requirements and the gateway's allocated limit.

    Inline mode preserves the bounded JSON-in-message contract on text adapters.
    Each concurrent caller owns its own receipt, including on failed requests.
    """
    inline_schema: bool = False
    visible_floor: int = 0
    total_floor: int = 0
    total_ceiling: int | None = None
    limit: int | None = field(default=None, init=False)
    ceiling: int | None = field(default=None, init=False)


def estimate_input(messages: list[dict], schema: dict | None) -> int:
    """Charge for message framing and one schema, whether native or inline.

    Keep the calculation local even on a cold machine without a tokenizer.
    Report this byte-based estimate separately from billed input counters.
    """
    def size(data):
        return len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
    count = size(messages) + (size(schema) if schema is not None else 0)
    return 16 + 5 * len(messages) + (count + 2) // 3


def _count(value):
    return type(value) is int and 0 <= value <= 1_000_000_000


def _mode(params):
    if isinstance(params, dict):
        thinking = params.get("thinking")
        if isinstance(thinking, dict) and thinking.get("type") in ("enabled", "disabled"):
            return thinking["type"]
        effort = params.get("reasoning_effort")
        if effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max"):
            return effort
    # An unsupported intent to disable thinking gives no evidence of a reduction.
    return "default"


@dataclass(frozen=True)
class _Sample:
    route: tuple[str, str, str]
    task: tuple[str, str]
    inputs: int | None
    outputs: int
    reasoning: int | None
    truncated: bool
    shape: int


def _sample(row):
    if row.get("cache_hit") or row.get("status") not in ("success", "truncated", "invalid_format", "format_repair"):
        return None
    total = row.get("output_tokens")
    hidden = row.get("reasoning_tokens")
    if not _count(total) or not total or (hidden is not None and (not _count(hidden) or hidden > total)):
        return None
    policy = row.get("reasoning_policy") or {}
    if not isinstance(policy, dict):
        return None
    mode = _mode(policy.get("applied", policy.get("requested")))
    operation = policy.get("operation") or row.get("operation")
    fields = (row.get("provider"), row.get("model"), row.get("stage"), operation)
    if not all(isinstance(v, str) and v for v in fields):
        return None
    inputs = row.get("input_tokens")
    budget = policy.get("budget") or {}
    shape = budget.get("shape_tokens") if isinstance(budget, dict) else None
    return _Sample((fields[0], fields[1], mode), fields[2:],
                   inputs if _count(inputs) and inputs else None, total, hidden,
                   row.get("finish_reason") == "length" or row.get("status") == "truncated",
                   shape if _count(shape) else 0)


def _tail(values):
    """Nearest-rank upper decile, retaining the peak in small samples."""
    return sorted(values)[ceil(.9 * len(values)) - 1] if values else 0


def _relative(new, old):
    return max(.75, min(1.75, sqrt(new / old))) if old and new else 1.0


def _demand(samples, task, mode, inputs, shape, *, protect_first_attempt):
    # A sublinear prior for input-dependent work, plus direct JSON construction.
    # Visible size includes variable list occupancy and string lengths. Low effort
    # can reduce the reasoning prior, never the space reserved for the answer.
    width = sqrt(inputs)
    # The input and schema often describe the very same repeated objects.
    # Combine their scales without paying for the entire inventory twice.
    visible = 512 + hypot(40 * width, 1.25 * shape)
    effort = {"disabled": .25, "none": .25, "minimal": .55, "low": .75}.get(mode, 1.0)
    reasoning = (1536 + 64 * width + .2 * shape) * effort
    # With no recovery, cheap prior batches must not remove the headroom of
    # a fresh request of this size. Round the prior and its margin separately,
    # just as for an empty history. Measured demand can still raise the limit.
    floor = 2 * ceil(reasoning) if protect_first_attempt and effort == 1.0 else 0
    peers = [s for s in samples if s.task == task]
    hidden, answers, combined = [], [], []
    censored = lower = 0
    for s in peers:
        scale = _relative(inputs, s.inputs)
        if s.truncated:
            # A length stop is right-censored. Never train on its empty JSON,
            # or count missing reasoning telemetry as a measured zero.
            lower = max(lower, s.outputs)
            censored = max(censored, s.reasoning or 0)
            continue
        combined.append(s.outputs * scale)
        if s.reasoning is not None:
            hidden.append(s.reasoning * scale)
            answers.append((s.outputs - s.reasoning) * _relative(shape, s.shape))
    # With sparse task data, share only reasoning measurements across tasks
    # on this exact route and effort. JSON lengths stay local to the task.
    route = [s.reasoning * _relative(inputs, s.inputs) for s in samples
             if s.reasoning is not None and not s.truncated]
    # A new task can require much more reasoning than unrelated work on the
    # same route. Allow one extra input/shape prior, tapering with measured
    # task completions. Explicit reductions already opt into a smaller prior.
    # This is a planning heuristic, not a bound on the provider's reasoning.
    margin = ceil(reasoning / sqrt(1 + len(hidden))) if effort == 1.0 else 0
    if route:
        reasoning += .35 * _tail(route) / (1 + len(hidden))
    if hidden:
        # Change confidence gradually. Reserve a safety margin over the high
        # tail, including measured zero-thinking responses on verified routes.
        weight = min(.7, len(hidden) / (len(hidden) + 4))
        # A single observation gives no estimate of variability. Start with
        # twice its upper tail and taper the margin as evidence accumulates.
        high = (1.5 + .5 / len(hidden)) * _tail(hidden)
        reasoning = max(high, (1 - weight) * reasoning + weight * high)
        visible = max(visible, 1.5 * _tail(answers))
    reasoning += margin
    reasoning = max(reasoning, 1.5 * censored)
    # If the provider only gave total output, it still supplies evidence for
    # the shared ceiling. A truncated total requires room for an entire answer.
    reasoning = max(reasoning, 1.5 * _tail(combined) - visible, 1.5 * lower)
    if lower:
        reasoning = max(reasoning, 1.25 * (1536 + 64 * width) * effort)
    return (max(floor, ceil(reasoning)), ceil(visible), len(peers), sum(s.truncated for s in peers),
            len(hidden), margin, floor)


def _ceiling(max_tokens, max_output_tokens, max_context_tokens, inputs):
    allowed = {"caller": max_tokens} if max_tokens is not None else {"automatic": AUTO_CEILING}
    if max_output_tokens is not None:
        allowed["model"] = max_output_tokens
    if max_context_tokens is not None:
        if not _count(max_context_tokens):
            raise LLMConfigurationError("Invalid context capacity")
        # Keep framing slack in addition to the local input estimate.
        allowed["context"] = max_context_tokens - inputs - min(512, ceil(.05 * inputs))
    if not all(_count(v) and v > 0 for v in allowed.values()):
        raise LLMConfigurationError("No positive completion budget remains within the configured limits")
    name = min(allowed, key=allowed.get)
    return allowed[name], name


class BudgetHistory:
    """Bounded numeric telemetry for one gateway. No cross-session state or request I/O."""

    def __init__(self):
        self._lock = Lock()
        self._samples = deque(maxlen=_WINDOW)

    def observe(self, row: dict):
        value = _sample(row)
        if value is not None:
            with self._lock:
                self._samples.append(value)

    def plan(self, *, provider: str, model: str, stage: str, operation: str, policy: dict,
             input_tokens: int, schema: dict | None = None, max_tokens: int | None = None,
             max_output_tokens: int | None = None, max_context_tokens: int | None = None,
             visible_floor: int = 0, total_floor: int = 0, total_ceiling: int | None = None,
             stop_on_first_error: bool = False) -> dict:
        if not _count(input_tokens):
            raise LLMConfigurationError("Invalid estimated input token count")
        shape = measure_output(schema)
        mode = _mode(policy.get("requested"))
        with self._lock:
            samples = [s for s in self._samples if s.route == (provider, model, mode)]
        reasoning, visible, peers, truncated, measured, margin, floor = _demand(
            samples, (stage, operation), mode, input_tokens, shape.visible_tokens,
            protect_first_attempt=stop_on_first_error and max_tokens is None and schema is not None)
        if not _count(visible_floor) or not _count(total_floor):
            raise LLMConfigurationError("Invalid completion reserve")
        visible = max(visible, visible_floor)
        ceiling, bound = _ceiling(max_tokens, max_output_tokens, max_context_tokens, input_tokens)
        if total_ceiling is not None:
            if not _count(total_ceiling) or total_ceiling < 1:
                raise LLMConfigurationError("Invalid completion ceiling")
            if total_ceiling < ceiling:
                ceiling, bound = total_ceiling, "workflow"
        requested = reasoning + visible
        # Preserve an explicit caller allocation. Never enlarge it or override
        # the provider/context bound. Automatic budgets round up to 128 tokens.
        target = max_tokens if max_tokens is not None else max(total_floor, (requested + 127) // 128 * 128)
        limit = min(ceiling, target)
        # Only the sum is enforceable. If clipped, keep both buckets present
        # and expose the shortfall rather than reporting a fictitious guarantee.
        reserved = visible if requested <= limit else min(limit, max(1, ceil(limit * visible / requested)))
        return dict(version=BUDGET_VERSION, mode=mode, input_tokens=input_tokens,
                    shape_tokens=shape.visible_tokens, shape_fingerprint=shape.fingerprint,
                    shape_limited=shape.limited, visible_floor=visible_floor, samples=len(samples), task_samples=peers,
                    reasoning_samples=measured, reasoning_margin=margin, reasoning_floor=floor,
                    truncated_samples=truncated, reasoning_demand=reasoning, visible_demand=visible,
                    reasoning_tokens=limit-reserved, visible_tokens=reserved, limit=limit,
                    ceiling=ceiling, bound=bound, total_floor=total_floor,
                    shortfall=max(0, max(requested, total_floor)-limit))
