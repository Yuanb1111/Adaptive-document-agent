"""Bind split header dates to the original printed year and duration groups."""
from dataclasses import dataclass
from datetime import date
from itertools import groupby
import re

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from .positioned_headers import positioned_tiers

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTH = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?"
_DAY = re.compile(rf"\b(?:{_MONTH}\s+\d{{1,2}}|\d{{1,2}}\s+{_MONTH})(?!\w)", re.I)
_FLOW = re.compile(r"(FY|[1-9]M|1[01]M)\s?((?:19|20)\d{2})")
_BALANCE = re.compile(r"(?:19|20)\d{2}-\d{2}-\d{2}")
_TIER_WORD = re.compile(r"(?:for|the|as|of|at|and|fiscal|financial|ended|ending|years?|months?|"
                        + _MONTH + "|" + "|".join(MONTH_COUNTS) + ")", re.I)


@dataclass(frozen=True)
class Header:
    page: int
    start: int
    end: int
    dates: dict[str, str]
    refs: tuple[str, ...]
    printed_periods: tuple[str, ...] = ()


def header_trace(reading, row):
    """Expose the same physical header to authors, reviewers and speaker notes."""
    header = reading.headers.get((row.page, row.source))
    if not header or any(c.period not in header.dates and c.period not in header.printed_periods
                         for c in row.cells):
        return {}
    trace = dict(header_references=list(header.refs),
                 printed_header=reading.pages[row.page].text[header.start:header.end],
                 header_span=[header.start, header.end])
    if all(c.period in header.dates for c in row.cells):
        trace["period_ends"] = [header.dates[c.period] for c in row.cells]
    return trace


def _collapse(items):
    return [item for item, _ in groupby(items)]


def _heading_tier(text):
    """Exclude captions, note numbers and figures belonging to the previous table."""
    if (not text.strip() or len(text) > 95 or _YEAR.search(text)
            or text.rstrip().endswith((".", ":"))):
        return False
    words = re.findall(r"[^\W\d_]+", text)
    if words:
        return all(_TIER_WORD.fullmatch(w) for w in words)
    return bool(re.fullmatch(r"\s*(?:[1-9]|1[0-2])\s*", text))


def _header_span(table, page, lines, start, end):
    def pattern(items):
        return r"\s+".join(map(re.escape, " ".join(items).split()))

    core = "(" + pattern(lines[start:end + 1]) + ")"

    def unique(prefix="", suffix=""):
        matches = list(re.finditer(r"(?<!\S)" + prefix + core + suffix + r"(?!\S)", page.text))
        return matches[0].span(1) if len(matches) == 1 else None

    if span := unique():
        return span
    # The same header can appear twice. Require a contiguous, unique match
    # with the caption above or the exact following units and first data row.
    for pos in range(start-1, -1, -1):
        if span := unique(prefix=pattern(lines[pos:start]) + r"\s+"):
            return span
    body = getattr(table, "raw_body_lines", ())
    if body:
        return unique(suffix=r"\s+" + pattern([*lines[end + 1:], body[0]]))
    return None


def _bind(periods, year_line, heading):
    years = _YEAR.findall(year_line)
    days = _DAY.findall(heading)
    if not days or not years or _YEAR.search(heading):
        return {}
    if all(_BALANCE.fullmatch(p) for p in periods):
        # A shared year may cover several different snapshot dates. Only use
        # the dates already bound by the geometric extractor, in printed order.
        if not re.search(r"\bas\s+(?:of|at)\b", heading, re.I):
            return {}
        printed = [p[:4] for p in periods]
        if years != printed and years != _collapse(printed):
            return {}
        spans = _collapse(p[5:] for p in periods)
        if len(days) != len(spans):
            return {}
        for token, suffix in zip(days, spans):
            if f"2000-{suffix}" not in literal_calendar_dates(f"{token} 2000"):
                return {}
        for p in periods:
            try:
                date.fromisoformat(p)
            except ValueError:
                return {}
        return {p: p for p in periods}
    matches = [_FLOW.fullmatch(p) for p in periods]
    if not all(matches) or [m[2] for m in matches] != years:
        return {}
    groups = _collapse(m[1] for m in matches)
    if len(days) != len(groups) or len(set(groups)) != len(groups):
        return {}
    # A year-end heading cannot serve as evidence for the next interim
    # column. The order of the duration groups must also be visible.
    labels = [m[1].lower() for m in re.finditer(r"\b(year|month)s?\b", heading, re.I)]
    if labels != ["year" if k == "FY" else "month" for k in groups]:
        return {}
    durations = re.findall(r"\b(?:" + "|".join(MONTH_COUNTS) + r"|[1-9]|1[0-2])\b",
                           _DAY.sub(" ", heading), re.I)
    if [month_count(d) for d in durations] != [int(k[:-1]) for k in groups if k.endswith("M")]:
        return {}
    endings = dict(zip(groups, days))
    result = {}
    for period, match in zip(periods, matches):
        dates = literal_calendar_dates(f"{endings[match[1]]} {match[2]}")
        if len(dates) != 1:
            return {}
        result[period] = dates.pop()
    return result


def _stacked(table, page, lines, end, periods):
    matches = [_FLOW.fullmatch(p) for p in periods]
    if not all(matches):
        return None
    years = [m[2] for m in matches]
    bases = [m[1] for m in matches]
    if lines[end].split() != years:
        return None
    groups = [list(chunk) for _, chunk in groupby(matches, lambda m: m[1])]
    if len(groups) != len(set(bases)):
        return None
    candidates = {}
    for start, physical, columns in positioned_tiers(page, lines, end, years, bases):
        dates = {}
        for group, label in zip(groups, columns, strict=True):
            if not _heading_tier(label):
                break
            dates.update(_bind([m[0] for m in group], " ".join(m[2] for m in group), label))
        if len(dates) != len(periods):
            continue
        anchored = [*lines[:start], *physical, *lines[end+1:]]
        if span := _header_span(table, page, anchored, start, end):
            candidates[span] = dates
    return next(iter(candidates.items())) if len(candidates) == 1 else None


def period_header(table, page, passages):
    """A header counts only when its complete physical span can be cited."""
    periods = _collapse(p for p in table.column_periods if p)
    if (table.page != page.page_number or not periods or len(set(periods)) != len(periods)
            or any(r.alignment_status != "resolved" for r in table.rows)):
        return None
    lines = table.raw_header_lines or []
    for end, line in enumerate(lines):
        # A printed FY/6M code can be traced without authorizing any date.
        if line.split() == periods and all(_FLOW.fullmatch(p) for p in periods):
            if span := _header_span(table, page, lines, end, end):
                lo, hi = span
                refs = tuple(k for k, part in passages.items() if part.start < hi and part.end > lo)
                if refs:
                    return Header(page.page_number, lo, hi, {}, refs, tuple(periods))
            continue
        if not _YEAR.search(line) or not re.fullmatch(r"\s*(?:note[s]?\s+)?(?:(?:19|20)\d{2}\s*)+", line, re.I):
            continue
        start = end
        while start > 0 and _heading_tier(lines[start - 1]):
            start -= 1
        mapping = _bind(periods, line, " ".join(lines[start:end]))
        span = _header_span(table, page, lines, start, end) if mapping else None
        if not span and (stacked := _stacked(table, page, lines, end, periods)):
            span, mapping = stacked
        if span:
            lo, hi = span
            refs = tuple(k for k, part in passages.items() if part.start < hi and part.end > lo)
            if refs:
                return Header(page.page_number, lo, hi, mapping, refs)
    return None
