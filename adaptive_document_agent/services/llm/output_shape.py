"""Estimate the visible size of one JSON answer from the actual response schema.

These are provider-independent planning estimates. A schema constrains possible
answers. Validation and model/context limits live elsewhere.
"""

from dataclasses import dataclass
from hashlib import sha256
from math import ceil, isqrt, log2
from typing import NamedTuple


@dataclass(frozen=True)
class OutputShape:
    visible_tokens: int
    fingerprint: str
    limited: bool = False


_MAX_TOKENS = 1_000_000
_MAX_WORK = 16_384
_MAX_DEPTH = 48


class _Part(NamedTuple):
    tokens: int
    key: str


def _part(kind: str, tokens: int, *features) -> _Part:
    # Features contain counts, type tags and child digests only. Even property
    # names and enum literals can be derived from private source material.
    key = sha256(repr((kind, tokens, features)).encode("ascii")).hexdigest()
    return _Part(min(tokens, _MAX_TOKENS), key)


_UNKNOWN = _part("unknown", 32)
_NULL = _part("null", 1)


def _width(value: str) -> int:
    # Approximate three UTF-8 bytes per token, including a charge for quotes.
    # Avoid encoding an entire large literal when computing the estimate.
    sample = value[:512]
    size = len(sample.encode("utf8", "replace")) + len(value) - len(sample)
    return 2 + (size + 2) // 3


class _Limit(Exception):
    pass


class _Measure:
    def __init__(self, root: dict):
        self.root = root
        self.remaining = _MAX_WORK
        self.active: set[int] = set()
        self.memo: dict[int, _Part] = {}
        self.limited = False
        self.cutoffs = 0

    def charge(self, count: int) -> None:
        self.remaining -= count
        if self.remaining < 0:
            raise _Limit

    def count(self, node: dict, key: str, default: int) -> int:
        n = node.get(key, default)
        if type(n) is not int or n < 0:
            self.limited = True
            return default
        if n > _MAX_TOKENS:
            self.limited = True
        return min(n, _MAX_TOKENS)

    @staticmethod
    def occupancy(lo: int, hi: int) -> float:
        # Assume one item at capacity one, then half an extra item per
        # doubling to avoid multiplying nested maxima. Charge every
        # required position at full cost.
        return max(lo, 1 + log2(hi) / 2 if hi else 0)

    def resolve(self, ref: str) -> _Part:
        # Only local JSON pointers. No URL, file or external schema access.
        if ref == "#":
            return self.walk(self.root)
        if isinstance(ref, str) and ref.startswith("#/") and len(ref) <= 1024:
            target = self.root
            for key in ref[2:].split("/"):
                if isinstance(target, dict):
                    target = target.get(key.replace("~1", "/").replace("~0", "~"))
                elif (isinstance(target, list) and len(key) <= 9 and key.isascii()
                      and key.isdecimal() and int(key) < len(target)):
                    target = target[int(key)]
                else:
                    break
            else:
                return self.walk(target)
        self.limited = True
        return _UNKNOWN

    def walk(self, node: dict) -> _Part:
        self.charge(1)
        ident = id(node)
        if not isinstance(node, dict) or ident in self.active or len(self.active) >= _MAX_DEPTH:
            self.limited = True
            self.cutoffs += 1
            return _UNKNOWN
        if ident in self.memo:
            return self.memo[ident]
        before = self.cutoffs
        self.active.add(ident)
        part = self.describe(node)
        self.active.remove(ident)
        # A recursive path can hit a different ancestor on the next visit.
        if self.cutoffs == before:
            self.memo[ident] = part
        if part.tokens == _MAX_TOKENS:
            self.limited = True
        return part

    def literal(self, value) -> int:
        if isinstance(value, str):
            return _width(value)
        if value is None or isinstance(value, bool):
            return 1
        if isinstance(value, (int, float)):
            return 6
        self.limited = True
        return _UNKNOWN.tokens

    def describe(self, node: dict) -> _Part:
        if "$ref" in node:
            return self.resolve(node["$ref"])
        if "const" in node:
            return _part("literal", self.literal(node["const"]))
        choices = node.get("enum")
        if isinstance(choices, list) and choices:
            self.charge(len(choices))
            # The answer contains a single choice, never the entire catalog.
            return _part("literal", max(map(self.literal, choices)))
        for key in ("anyOf", "oneOf", "allOf", "type"):
            options = node.get(key)
            if isinstance(options, list) and options:
                self.charge(len(options))
                parts = sorted(self.typed(node, t) if key == "type" else self.walk(t) for t in options)
                if key == "allOf":
                    if "properties" in node:
                        parts.append(self.object(node))
                    return _part("combined", sum(p.tokens for p in parts), parts)
                # An exclusive choice emits one branch. Nullable fields still
                # need room for the actual object when evidence is available.
                present = [p for p in parts if p != _NULL] or parts
                mean = sum(p.tokens for p in present) // len(present)
                return _part("choice", mean, parts)
        return self.typed(node, node.get("type"))

    def typed(self, node: dict, kind: str | None) -> _Part:
        if kind == "object" or (kind is None and "properties" in node):
            return self.object(node)
        if kind == "array" or (kind is None and "items" in node):
            return self.array(node)
        if kind == "string":
            lo = self.count(node, "minLength", 0)
            hi = self.count(node, "maxLength", 48)
            # Short fields can be filled completely. Long fields have loose
            # ceilings, so anticipated occupancy grows sublinearly.
            typical = min((hi + 2) // 3, 3 * isqrt(hi))
            return _part("string", 2 + max((lo + 2) // 3, typical), lo, hi)
        if kind == "boolean":
            return _part("boolean", 1)
        if kind == "integer":
            return _part("integer", 4)
        if kind == "number":
            return _part("number", 7)
        if kind == "null":
            return _NULL
        self.limited = True
        return _UNKNOWN

    def object(self, node: dict) -> _Part:
        props, required = node.get("properties", {}), node.get("required", [])
        if not isinstance(props, dict) or not isinstance(required, list):
            self.limited = True
            return _UNKNOWN
        self.charge(len(required))
        mandatory = {name for name in required if isinstance(name, str)}
        fields = []
        tokens = 2
        for key, value in props.items():
            part = self.walk(value)
            width = _width(key) if isinstance(key, str) else 4
            cost = width + 2 + part.tokens
            # An optional key can be absent together with its separator/value.
            tokens += cost if key in mandatory else (cost + 1) // 2
            fields.append((width, key in mandatory, part))
        extra = node.get("additionalProperties")
        if isinstance(extra, dict) or extra is True or (not props and extra is None):
            item = self.walk(extra) if isinstance(extra, dict) else _UNKNOWN
            lo = max(0, self.count(node, "minProperties", 0) - len(props))
            hi = max(0, self.count(node, "maxProperties", len(mandatory) + 16) - len(mandatory))
            tokens += ceil(self.occupancy(lo, hi) * (6 + item.tokens))
            fields.append((0, False, item))
        return _part("object", tokens, sorted(fields))

    def array(self, node: dict) -> _Part:
        prefix = node.get("prefixItems")
        parts = [self.walk(c) for c in prefix] if isinstance(prefix, list) else []
        lo = self.count(node, "minItems", len(parts))
        hi = self.count(node, "maxItems", 4)
        n = max(self.occupancy(lo, hi), len(parts))
        tokens = 2 + sum(p.tokens + 1 for p in parts)
        item = _NULL
        if n > len(parts) and node.get("items") is not False:
            item = self.walk(node.get("items"))
            tokens += ceil((n - len(parts)) * (item.tokens + 1))
        return _part("array", tokens, lo, hi, parts, item)


def measure_output(schema: dict | None) -> OutputShape:
    """Return a bounded size estimate and a content-free structural fingerprint."""
    if schema is None:
        return OutputShape(*_part("text", 0))
    measure = _Measure(schema)
    try:
        part = measure.walk(schema)
    except _Limit:
        part = _part("work_limit", _MAX_TOKENS)
    return OutputShape(*part, limited=measure.limited or part.tokens == _MAX_TOKENS)
