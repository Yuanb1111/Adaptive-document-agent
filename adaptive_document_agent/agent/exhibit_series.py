"""Map a complete source series to an independently stated comparison.

The physical list determines the date/value pairs. A later attribution can
select an interval, but cannot reorder, discard or repair any of those pairs.
"""
from dataclasses import replace

from adaptive_document_agent.document_model.series import canonical_series_partition_key
from adaptive_document_agent.services.claim_facts import ChangeEndpoint, Reference, Role, SeriesInterval
from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words
from adaptive_document_agent.services.subject_references import _names

from .change_evidence import _cut
from .change_series import _list_separator, _parallel, _series_rows
from .exhibit_causality import CausalEvidence, _direction_kind, _link_positions, _resumes
from .exhibit_level_evidence import checked_level, printed_levels
from .exhibit_periods import PeriodMention, _column, _label, mentions
from .operating_evidence import _sentences


def check_alias(subject, path, periods, amounts, coordinates, observations, pages):
    """A different source name requires one identifiable path at the printed precision."""
    name = keys(subject.text)
    if name == keys(path[0].metric_original):
        return
    scope = f"{path[0].period} to {path[-1].period}"
    if not coordinates.get(scope):
        raise ValueError("Missing the comparison that establishes the displayed alias")
    for pair in coordinates[scope]:
        if pair.rows == (path[0].id, path[-1].id):
            continue
        other = [observations[oid] for oid in pair.rows]
        if all(keys(row.metric_original) == name for row in other):
            raise ValueError("The source name identifies another displayed measure")
        alternative = _series_rows(periods, other, coordinates, observations, pages)
        if not alternative:
            continue
        try:
            for amount, row in zip(amounts, alternative, strict=True):
                checked_level(amount, row, True)
        except ValueError:
            continue
        raise ValueError("The dated amounts cannot distinguish the displayed series")


def _list_subject(source: Reference, name, amounts, periods, *, grouped=False) -> Reference:
    """Both calendar-first and value-first lists need explicit ordered correspondence."""
    hits = list(occurrences(source.text, name))
    if len(hits) != 1 or len(periods) < 2 or len(amounts) != len(periods):
        raise ValueError("Expected one subject and equal numbers of dates and levels")
    subject = original(source, hits[0])
    dates = [p.source for p in periods]
    if set(keys(source.text)).intersection({"not", "no", "never", "neither", "without"}):
        raise ValueError("A negated list cannot supply a reported level")
    if amounts[0].start < dates[0].start:
        if (subject.end > amounts[0].start or not list(_names(source.text, name))
                or not _parallel(source, subject, amounts, periods)):
            raise ValueError("The reported lists do not pair these amounts and dates")
        return subject

    def gap(left, right):
        return source.text[left.end-source.start:right.start-source.start]

    # A coordinated day/month is physically shared by successively longer
    # spans. Distinct dates, like distinct amounts, need actual list separators.
    if not (dates[-1].end <= subject.start < subject.end <= amounts[0].start
            and all(a.start == b.start or _list_separator(gap(a, b))
                    or grouped and keys(gap(a, b)) == ("and", "the") and periods[i].duration != periods[i+1].duration
                    for i, (a, b) in enumerate(zip(dates, dates[1:])))
            and all(_list_separator(gap(a, b)) for a, b in zip(amounts, amounts[1:]))
            and keys(source.text[amounts[-1].end-source.start:]) in {
                (",", "respectively", "."), ("respectively", "."), (",", "respectively"), ("respectively",)}
            and keys(gap(subject, amounts[0])) in {
                ("of",), ("amounted", "to"), ("was",), ("were",), ("totaled",), ("stood", "at")}):
        raise ValueError("The reported lists do not pair these dates and amounts")
    before = keys(gap(dates[-1], subject))
    if set(before) - {",", "our", "the", "its", "their", "we", "recorded", "reported", "had"}:
        raise ValueError("The dated list changes the named subject")
    return subject


def _complete_path(periods, rows, coordinates, observations, pages):
    """Validate the entire reported trajectory, including values outside the claim."""
    first, last = rows
    partition = canonical_series_partition_key(first)
    candidates = {}
    for scope, facts in coordinates.items():
        for fact in facts:
            if fact.role != Role.OBSERVATION:
                continue
            oid, = fact.rows
            row = observations.get(oid)
            if (not row or keys(row.metric_original) != keys(first.metric_original)
                    or canonical_series_partition_key(row) != partition):
                continue
            if row.period != scope or row.id != oid or fact.scope != scope or row.period in candidates:
                raise ValueError("Detached or ambiguous displayed observation in the series")
            candidates[row.period] = row
    matched, normalized = [], []
    for period in periods:
        options = [row for row in candidates.values() if _label(row) == period.label]
        if len(options) != 1 or options[0].value is None or not options[0].raw_value:
            raise ValueError("Each printed date needs one displayed observation of this measure")
        row, = options
        axis, closing = _column(row, period, pages)
        if not closing or axis == "date" and row.period_end and row.period_end != closing:
            raise ValueError("Missing or conflicting calendar evidence for a series observation")
        matched.append(row)
        normalized.append(replace(period, label=row.period, closing=closing))
    path = _series_rows(normalized, (matched[0], matched[-1]), coordinates, observations, pages)
    if not path or path != matched or first not in path or last not in path:
        raise ValueError("The full series must form one displayed chronological path")
    for row in candidates.values():
        if row in matched:
            continue
        closing = row.period if normalized[0].duration is None else row.period_end
        if closing and normalized[0].closing < closing < normalized[-1].closing:
            raise ValueError("A displayed observation is missing from the reported sequence")
    return path, normalized


def _position(qualifier: PeriodMention, periods) -> int:
    """A bare year can point into a list, but cannot create a closing date."""
    raw = qualifier.source.text.strip()
    if raw.isdigit():
        matches = [i for i, p in enumerate(periods)
                   if p.duration in (None, "FY") and p.closing[:4] == raw]
    else:
        matches = [i for i, p in enumerate(periods)
                   if qualifier.label == p.label and (not qualifier.closing or qualifier.closing == p.closing)]
    if len(matches) != 1:
        raise ValueError("The change qualifier does not uniquely identify a level of the series")
    return matches[0]


def _bounds(event, periods):
    stated = mentions(event)
    if len(stated) == 2:
        start, end = stated
        between = keys(event.text[start.source.end-event.start:end.source.start-event.start])
        before = keys(event.text[:start.source.start-event.start])[-1:]
        if (before, between) not in {(("from",), ("to",)), (("between",), ("and",))}:
            raise ValueError("The source endpoints must describe one continuous interval")
    return [_position(p, periods) for p in stated], tuple(p.source for p in stated)


def _previous_interval(statement, subject, periods, levels, magnitude, boundary):
    """A previous event can establish a boundary, never a second event's cause."""
    link = next(_link_positions(statement.text), None)
    previous = _cut(statement, 0, link[0]) if link else statement
    signs = [s for w in words(previous.text) if (s := _direction_kind(w.value))]
    if len(signs) != 1 or set(keys(previous.text)).intersection({"not", "never", "no", "without"}):
        raise ValueError("A prior boundary needs a unique affirmative change")
    _resumes(previous.text, subject.text, signs[0], named=True)
    positions, refs = _bounds(previous, periods)
    if (len(positions) != 2 or positions[0] >= positions[1]
            or (boundary is not None and positions[0] != boundary)):
        raise ValueError("The prior event must state both ends of the adjoining interval")
    a, b = positions
    check_direction(levels[a:b+1], magnitude, signs[0])
    return b, refs[-1]


def check_direction(levels, magnitude, direction):
    values = [abs(r.value) if magnitude else r.value for r in levels]
    if any((a >= b if direction == "increase" else a <= b) for a, b in zip(values, values[1:])):
        raise ValueError("A change in direction requires separate intervals")


def series_interval(causal: CausalEvidence, rows, magnitude, coordinates, observations, pages
                    ) -> SeriesInterval | None:
    """Resolve only an explicitly paired series and its own local change statement."""
    excerpt = causal.excerpt
    statements = [original(excerpt, s) for s in _sentences(excerpt.text)]
    current = next((i for i, s in enumerate(statements) if s.start <= causal.marker.start < s.end), None)
    if not current:
        return None
    change = statements[current]
    name = keys(causal.subject.text)
    candidates = [s for s in statements[:current]
                  if "respectively" in keys(s.text) and any(occurrences(s.text, name))]
    if not candidates:
        return None
    event = causal.event
    if causal.marker.start >= event.end:
        # The declaration can preserve the entire list as the event and the
        # repeated subject and direction inside the following causal link.
        if (statements[current-1] != event or causal.link.start != change.start
                or not causal.link.start <= causal.marker.start < causal.marker.end <= causal.link.end):
            raise ValueError("The sequence must own the immediately following change")
        local = causal.link
        gap = ()
    else:
        local = _cut(excerpt, max(event.start, change.start)-excerpt.start, event.end-excerpt.start)
        gap = keys(excerpt.text[local.end-excerpt.start:causal.link.start-excerpt.start])
    if printed_levels(local, [m.source for m in mentions(local)]):
        return None  # Inline dated levels own their own change.
    if len(candidates) != 1:
        raise ValueError("Multiple reported series could supply the change")
    source, = candidates
    prior = statements[statements.index(source)+1:current]
    if event.start < change.start and event.start != source.start:
        raise ValueError("The change is not attached to its reported sequence")
    if (set(gap) - {",", "is", "are", "was", "were", "mainly", "primarily", "largely"}
            or mentions(causal.link)):
        raise ValueError("Unbound context between the series event and its attribution")
    dates = mentions(source)
    amounts = printed_levels(source, [p.source for p in dates])
    subject = _list_subject(source, name, amounts, dates)
    path, dates = _complete_path(dates, rows, coordinates, observations, pages)
    check_alias(subject, path, dates, amounts, coordinates, observations, pages)
    levels = tuple(ChangeEndpoint(row.id, row.period, row.raw_value, row.value, subject, date.source,
                                  checked_level(amount, row, magnitude))
                   for row, date, amount in zip(path, dates, amounts, strict=True))
    positions, refs = _bounds(local, dates)
    previous = None
    boundary = witness = None
    for statement in prior:
        boundary, witness = _previous_interval(statement, subject, dates, levels, magnitude, boundary)
    if prior:
        previous = _cut(excerpt, prior[0].start-excerpt.start, prior[-1].end-excerpt.start)
    if not positions and not prior:
        left, right = 0, len(levels)-1
    elif len(positions) == 2 and (not prior or positions[0] == boundary):
        left, right = positions
    elif len(positions) == 1 and boundary is not None and witness is not None:
        # A terminal date alone supplies no baseline. It must continue an
        # explicit interval ending at its immediate predecessor in the list.
        left = boundary
        right, = positions
        if left + 1 != right:
            raise ValueError("The endpoint does not directly follow the previous reported interval")
        refs = (witness, *refs)
    else:
        raise ValueError("Missing or ambiguous local comparison in a reported series")
    if left >= right or (levels[left].observation, levels[right].observation) != tuple(row.id for row in rows):
        raise ValueError("Declared comparison differs from the attributed interval")
    return SeriesInterval(source, levels, left, right, refs, previous)
