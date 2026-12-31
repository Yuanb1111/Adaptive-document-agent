"""Recover rectangular, explicitly dated printed comparisons with optional CAGR legends."""
from collections.abc import Iterator
from decimal import Decimal
import re

from .figure_sources import (
    CURRENCY, NUMBER, SCALE, Candidate, Component, half_unit, number, span,
)
from .reading import Reading

_YEAR = r"(?:19|20)\d{2}[Ee]?"
_AXIS = re.compile(rf"(?m)^[ \t]*(?P<years>{_YEAR}(?:[ \t]+{_YEAR}){{1,24}})"
                   r"(?P<ranges>(?:[ \t]+(?:\d{2,4}[Ee]?[-–—]\d{2,4}[Ee]?)){0,3})[ \t]*\r?$")
_MONEY = re.compile(rf"(?im)^[ \t]*(?:Unit[:：]?[ \t]+)?(?:({CURRENCY})[ \t]+({SCALE})|"
                    rf"({SCALE})[ \t]+({CURRENCY}))(?!\w)")
_DASH = {"-", "–", "—", "N/A", "NA"}
_RATE = rf"(?:[−-]?{NUMBER}%|NA|N/A|[-–—])"
_CELL = re.compile(rf"(?:{NUMBER}|NA|N/A|[-–—])")
_RATE_ROW = re.compile(rf"(?im)^[ \t]*(\S[^%\r\n]{{0,114}}?)[ \t]+((?:{_RATE}[ \t]+){{0,2}}{_RATE})"
                       r"(?=[ \t]*(?:\r?$|\d))")
_TOTAL = re.compile(r"(?i)^(?:grand total|total|overall|aggregate)\b|^(?:合计|总计|合計|總計)")


def _range_label(raw: str, years: list[str]) -> str:
    out = []
    for part in re.split("[-–—]", raw.upper()):
        options = [v for v in years if v.endswith(part)]
        if len(options) != 1:
            return ""
        out.append(options[0])
    return "–".join(out)


def _labels_agree(a: str, b: str) -> bool:
    """Allow a single repeated descriptor omitted by a compressed label, never fuzzy synonyms."""
    a, b = a.casefold().split(), b.casefold().split()
    return a == b or (len(a) >= 2 and len(b) == len(a)+1
                       and any(a == b[:i] + b[i+1:] for i in range(len(b))))


def _legend(reading: Reading, page: int, lo: int, hi: int, prior: str, last: str) -> dict:
    text = reading.pages[page].text
    head = list(re.finditer(r"(?im)\bCAGR[ \t]+((?:\d{4}[Ee]?[-–—]\d{4}[Ee]?[ \t]*)+)", text[lo:hi]))
    if not head:
        return {}
    periods = re.split(r"\s+", head[-1][1].strip().upper().replace("-", "–").replace("—", "–"))
    interval = prior + "–" + last
    if periods.count(interval) != 1:
        return {}
    index = periods.index(interval)
    result = {}
    for m in _RATE_ROW.finditer(text, lo+head[-1].end(), hi):
        rates = m[2].split()
        name = " ".join(m[1].split())
        if len(rates) == len(periods) and name not in result:
            result[name] = (rates[index], span(reading, page, m.start(), m.end()))
        elif name in result:
            return {}
    return result


def _rectangular(text: str, start: int, years: int, rates: int) -> list:
    rows = []
    for m in re.compile(r"(?m)^([^\n]+)$").finditer(text, start):
        tokens = m[0].split()
        if not tokens:
            continue
        name = " ".join(tokens[:-(years+rates)])
        cells = tokens[-(years+rates):]
        if (not name or len(name) > 95 or not re.search(r"[^\W\d_]", name)
                or not all(_CELL.fullmatch(c) for c in cells[:years])
                or not all(re.fullmatch(_RATE, c) for c in cells[years:])):
            if sum(bool(_CELL.fullmatch(c)) for c in tokens) >= max(2, years-1):
                return []
            break
        rows.append((name, cells[:years], cells[years:], m))
    return rows


def _agrees(items: list[Component], total: Component, attr: str) -> bool:
    parts = [getattr(row, attr) for row in items if getattr(row, attr) not in _DASH]
    whole = getattr(total, attr)
    return bool(parts and whole not in _DASH
                and abs(sum(number(c) for c in parts)-number(whole))
                <= half_unit(whole)+sum(half_unit(c) for c in parts))


def _block(reading: Reading, page: int, axis: re.Match, lo: int) -> Candidate | None:
    text = reading.pages[page].text
    years = axis["years"].upper().split()
    dates = [int(y[:4]) for y in years]
    if sorted(set(dates)) != dates or years[0].endswith("E") or not years[-1].endswith("E"):
        return None
    base = max(i for i, y in enumerate(years) if not y.endswith("E"))
    if any(y.endswith("E") for y in years[:base]):
        return None
    periods = axis["ranges"].split()
    matrix = _rectangular(text, axis.end(), len(years), len(periods))
    if not 2 <= len(matrix) <= 9 or len({m[0].casefold() for m in matrix}) != len(matrix):
        return None
    units = list(_MONEY.finditer(text, lo, axis.start()))
    if len(units) != 1:
        return None
    u = units[0]
    unit = (u[1] or u[4]).upper() + " " + (u[2] or u[3]).lower()
    prior, last = years[base], years[-1]
    legend = _legend(reading, page, lo, axis.start(), prior, last)
    interval = _range_label(periods[-1], years) if periods else prior+"–"+last if legend else ""
    if periods and (not interval or not re.search(r"(?i)\bCAGR\b", text[lo:axis.start()])):
        return None
    items, total, matched = [], None, set()
    for name, values, rates, m in matrix:
        if values[-1] in _DASH or number(values[-1]) <= 0:
            return None
        source = span(reading, page, m.start(), m.end())
        rate, anchor = (rates[-1], source) if rates else ("", None)
        if legend:
            names = [k for k in legend if _labels_agree(name, k)]
            if len(names) != 1 or names[0] in matched:
                return None
            rate, anchor = legend[names[0]]
            matched.add(names[0])
        item = Component(name, values[-1], source, values[base], rate, anchor)
        if _TOTAL.match(name):
            if total:
                return None
            total = item
        else:
            items.append(item)
    if not 2 <= len(items) <= 8 or not interval or not interval.endswith("–"+last):
        return None
    if total and (not _agrees(items, total, "amount") or
                  (all(i.prior not in _DASH for i in items) and not _agrees(items, total, "prior"))):
        return None
    # Keep the printed rate horizon, including one that starts after the base year.
    basis = "按出厂价计" if re.search(r"(?i)\bby ex-factory price\b", text[u.start():axis.start()]) else ""
    context = (span(reading, page, lo, axis.end()),)
    return Candidate("ranking", unit, tuple(items), context, total, prior, last, interval, basis)


def rankings(reading: Reading, allowed: set[int]) -> Iterator[Candidate]:
    for n in sorted(allowed):
        text = reading.pages[n].text
        start = 0
        for axis in _AXIS.finditer(text):
            if candidate := _block(reading, n, axis, max(start, axis.start()-3200)):
                yield candidate
            start = axis.end()
