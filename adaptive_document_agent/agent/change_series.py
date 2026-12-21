"""Bind dated levels to the original cells of a single selected comparison."""
from dataclasses import dataclass
from datetime import date

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
from adaptive_document_agent.services.calendar_claims import (
    _COORDINATED_PERIOD, _DATED_PERIOD, literal_calendar_dates,
)
from adaptive_document_agent.services.claim_facts import ChangeEndpoint, Reference, Role
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys, original, words
from adaptive_document_agent.services.subject_references import _names
from adaptive_document_agent.validation.flow_date_notation import _column_closing

from .change_evidence import _amount, _cut


@dataclass(frozen=True)
class _Period:
    label: str
    closing: str
    duration: int | str | None
    source: Reference


def _periods(event):
    """A shared day belongs only to the coordinated years in its own date phrase."""
    for match in _DATED_PERIOD.finditer(event.text):
        dates = literal_calendar_dates(match[0])
        if len(dates) != 1:
            return
        closing = dates.pop()
        before = words(event.text[:match.start()])
        duration = None
        start = match.start()
        if before and before[-1].value == "ended":
            if len(before) < 2:
                return
            unit = before[-2].value
            if unit in {"year", "years"}:
                duration, start = "FY", before[-2].start
            elif unit in {"month", "months"} and len(before) >= 3:
                count = before[-3]
                if count.value not in MONTH_COUNTS and count.value not in map(str, range(1, 13)):
                    return
                duration, start = month_count(count.value), count.start
            else:
                return
        group = _COORDINATED_PERIOD.match(event.text, match.start())
        end = group.end() if group else match.end()
        for year in words(event.text[match.start("year"):end]):
            if not year.value.isdigit():
                continue
            try:
                day = date.fromisoformat(closing).replace(year=int(year.value)).isoformat()
            except ValueError:
                return
            label = day if not duration else ("FY" if duration == "FY" else f"{duration}M") + year.value
            yield _Period(label, day, duration, _cut(event, start, match.start("year")+year.end))


def _series_rows(periods, rows, coordinates, observations, pages):
    """Require a unique path through the displayed comparison graph, including interior cells."""
    labels = [p.label for p in periods]
    first, last = rows
    if (len(labels) < 2 or labels[0] != first.period or labels[-1] != last.period
            or len({p.duration for p in periods}) != 1
            or any(a.closing >= b.closing for a, b in zip(periods, periods[1:]))):
        return
    page_map = {p.page_number: p for p in pages}
    cache = {}
    path = [first]
    for p in periods[1:]:
        left = path[-1]
        scope = f"{left.period} to {p.label}"
        matches = [pair.rows[1] for pair in coordinates.get(scope, ())
                   if pair.role == Role.COMPARISON and pair.scope == scope
                   and len(pair.rows) == 2 and pair.rows[0] == left.id]
        if len(matches) != 1 or matches[0] not in observations:
            return
        row = observations[matches[0]]
        if (row.id != matches[0] or row.period != p.label or row.value is None
                or not any(f.rows == (row.id,) for f in coordinates.get(p.label, ()))
                or keys(row.metric_original) != keys(first.metric_original)
                or (row.unit, row.currency, row.unit_scale) != (first.unit, first.currency, first.unit_scale)):
            return
        path.append(row)
    if path[-1].id != last.id:
        return
    for period, row in zip(periods, path, strict=True):
        if period.duration:
            physical = _column_closing(row.model_copy(update={"period_end": None}),
                                       period.duration, period.closing[:4], page_map, cache)
            if ((physical or row.period_end) != period.closing
                    or row.period_end and row.period_end != period.closing):
                return
    return path


def _list_separator(text):
    return keys(text) in {(",",), ("and",), (",", "and")}


def _parallel(event, name, amounts, periods):
    """Two ordered lists must be explicitly paired by the author."""
    def between(a, b):
        return event.text[a.end-event.start:b.start-event.start]

    dates = [p.source for p in periods]
    return (keys(between(name, amounts[0])) in {("amounted", "to"), ("were",), ("was",), ("totaled",)}
            and all(_list_separator(between(a, b)) for a, b in zip(amounts, amounts[1:]))
            and keys(between(amounts[-1], dates[0])) in {("as", "of"), ("as", "at"), ("at",), ("for",), ("for", "the")}
            and all(a.start == b.start or _list_separator(between(a, b)) for a, b in zip(dates, dates[1:]))
            and keys(event.text[dates[-1].end-event.start:]) in {
                (",", "respectively", "."), ("respectively", "."), (",", "respectively"), ("respectively",)})


def _sequential(event, name, amounts, periods, direction):
    """Require each from/to level to have its own date and an unchanged predicate subject."""
    verbs = {"increase": {"increased", "rose", "grew"}, "decrease": {"decreased", "fell", "declined"}}
    cursor, marker = name.end, None
    for i, (amount, period) in enumerate(zip(amounts, periods, strict=True)):
        if not cursor <= amount.start < amount.end <= period.source.start:
            return
        gap = words(event.text[cursor-event.start:amount.start-event.start])
        if not gap or gap[-1].value != ("from" if not i else "to"):
            return
        middle = [w for w in gap[:-1] if w.value not in {",", "and", "further"}]
        if len(middle) > 1 or (not i and not middle):
            return
        if middle:
            word, = middle
            if word.value not in verbs[direction]:
                return
            marker = marker or _cut(event, cursor-event.start+word.start, cursor-event.start+word.end)
        join = keys(event.text[amount.end-event.start:period.source.start-event.start])
        allowed = {("for", "the"), ("for",)} if period.duration else {("as", "of"), ("as", "at"), ("at",), ("on",)}
        if join not in allowed:
            return
        cursor = period.source.end
    if all(w in {",", ".", "mainly", "primarily", "largely"} for w in keys(event.text[cursor-event.start:])):
        return marker


def series_endpoints(event, name, rows, magnitude, direction, resumed, coordinates, observations, pages):
    names = list(_names(event.text, name))
    if len(names) != 1:
        return
    subject = original(event, names[0])
    periods = list(_periods(event))
    amounts = [_cut(event, m.start(), m.end()) for m in _MONEY_QUANTITY.finditer(event.text)]
    if len(amounts) < 2 or len(amounts) != len(periods) or amounts[0].start < subject.end:
        return
    if resumed and _parallel(event, subject, amounts, periods):
        marker = resumed
    else:
        marker = _sequential(event, subject, amounts, periods, direction)
    if not marker:
        return
    path = _series_rows(periods, rows, coordinates, observations, pages)
    if not path:
        return
    values = [abs(r.value) if magnitude else r.value for r in path]
    if any((a >= b if direction == "increase" else a <= b) for a, b in zip(values, values[1:])):
        return
    levels = []
    for row, period, amount in zip(path, periods, amounts, strict=True):
        source = _amount(amount, row, magnitude)
        if not source:
            return
        levels.append(ChangeEndpoint(row.id, row.period, row.raw_value, row.value, subject, period.source, source))
    return marker, levels
