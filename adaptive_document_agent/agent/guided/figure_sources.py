"""Physical coordinates of printed category figures, independent of a report topic."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Literal

from .reading import Reading, encoded


NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
CURRENCY = r"(?:HK\$|US\$|RMB|HKD|USD|CNY|EUR|GBP)"
SCALE = r"(?:thousand|million|billion)"
CURRENCIES = {"HK$": "港元", "HKD": "港元", "US$": "美元", "USD": "美元",
              "RMB": "人民币", "CNY": "人民币", "EUR": "欧元", "GBP": "英镑"}
SCALES = {"thousand": ("千", 1_000), "million": ("百万", 1_000_000), "billion": ("十亿", 1_000_000_000)}


def number(raw: str) -> Decimal:
    """Keep precision for reconciliation; no missing or unknown value maps to zero."""
    return Decimal(raw.removesuffix("%").replace(",", ""))


def half_unit(raw: str) -> Decimal:
    return Decimal("0.5").scaleb(number(raw).as_tuple().exponent)


def unit_zh(unit: str) -> str:
    currency, scale = unit.split()
    return SCALES[scale][0] + CURRENCIES[currency]


@dataclass(frozen=True)
class PrintedSpan:
    page: int
    start: int
    end: int
    references: tuple[str, ...]

    def text(self, reading: Reading) -> str:
        return reading.pages[self.page].text[self.start:self.end]


def span(reading: Reading, page: int, start: int, end: int) -> PrintedSpan:
    refs = tuple(k for k in reading.by_page[page]
                 if reading.passages[k].start < end and reading.passages[k].end > start)
    if not refs or not 0 <= start < end <= len(reading.pages[page].text):
        raise ValueError("Unbound printed figure span")
    return PrintedSpan(page, start, end, refs)


@dataclass(frozen=True)
class Component:
    original: str
    amount: str
    source: PrintedSpan
    prior: str = ""
    rate: str = ""
    rate_source: PrintedSpan | None = None
    marker_x: float | None = None
    ordinal: int | None = None


@dataclass(frozen=True)
class Candidate:
    kind: Literal["ranking", "breakdown"]
    unit: str
    items: tuple[Component, ...]
    context: tuple[PrintedSpan, ...]
    total: Component | None = None
    start: str = ""
    end: str = ""
    interval: str = ""
    basis: str = ""
    # Only direct children of ONE demonstrated parent, expressed on the same original basis.
    parent_index: int | None = None
    children: tuple[Component, ...] = ()

    @property
    def identifier(self) -> str:
        # A row choice is valid only in the exact original block, including its context and order.
        return "F" + sha256(encoded(asdict(self)).encode()).hexdigest()[:12]

    @property
    def references(self) -> list[str]:
        parts = [*self.items, *self.children, *([self.total] if self.total else [])]
        spans = [*self.context, *(row.source for row in parts), *(row.rate_source for row in parts)]
        return list(dict.fromkeys(k for s in spans if s for k in s.references))

    @property
    def pages(self) -> list[int]:
        return sorted({int(k[1:k.index(".")]) for k in self.references})

    def catalog(self) -> dict:
        """Only the author assigns meaning and translated labels to these candidates."""
        rows = [dict(index=i, printed=c.original, amount=c.amount, prior=c.prior,
                     rate=c.rate, refs=c.source.references) for i, c in enumerate(self.items, 1)]
        info = dict(id=self.identifier, kind=self.kind, unit=self.unit, basis=self.basis,
                    first=self.start, last=self.end, rate_period=self.interval, rows=rows,
                    total=self.total.amount if self.total else "", references=self.references)
        if self.children:
            info["parent_row"] = self.parent_index + 1
            info["detail_rows"] = [dict(printed=c.original, amount=c.amount, rate=c.rate,
                                        refs=c.source.references) for c in self.children]
        return info

    def trace(self, reading: Reading) -> dict:
        """Preserve raw headings, lines and side labels including independent rate coordinates."""
        original = asdict(self)
        spans = [*self.context, *(row.source for row in (*self.items, *self.children))]
        if self.total:
            spans.append(self.total.source)
        spans.extend(r.rate_source for r in self.items if r.rate_source)
        if self.total and self.total.rate_source:
            spans.append(self.total.rate_source)
        # Notes are JSON. Eliminate tuple/list differences before the exact round-trip comparison.
        return dict(id=self.identifier, **json.loads(encoded(original)), originals=[s.text(reading) for s in spans])


def author_options(candidates: list[Candidate]) -> list[dict]:
    """Point to fuller schedules with identical numbers, without merging their evidence."""
    def signature(c):
        return (c.unit, c.basis, c.total.amount, tuple((r.amount, r.rate) for r in c.items))

    details = [(signature(c), c.identifier) for c in candidates if c.children and c.total]
    result = []
    for candidate in candidates:
        item = candidate.catalog()
        if candidate.kind == "breakdown" and candidate.total and not candidate.children:
            matches = [key for values, key in details if values == signature(candidate)]
            if matches:
                item["same_numbers_with_detail"] = matches
        result.append(item)
    return result


def catalog(reading: Reading, kind: str, allowed: set[int]) -> list[Candidate]:
    """Bound automatic choices to inspected pages. Do not recover an excluded comparison."""
    if not kind:
        return []
    from .printed_breakdown import breakdowns
    from .printed_ranking import rankings
    safe = {p for p in allowed if p in reading.pages and p not in reading.unaligned
            and not getattr(reading.pages[p], "requires_ocr", False)}
    if not safe:
        return []
    found = breakdowns(reading, safe) if kind == "breakdown" else rankings(reading, safe)
    return [c for c in found if c.kind == kind and set(c.pages) <= safe]


def plain_label(value: str) -> bool:
    return bool(value.strip() and not any(ord(c) < 32 for c in value)
                and not re.search(r"(?i)^\s*(?:[=+@-]|\{=|(?:https?|ftp)://|(?:mailto|internal|external):)", value))
