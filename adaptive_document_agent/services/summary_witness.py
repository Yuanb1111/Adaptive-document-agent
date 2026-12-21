"""Collect complete, source-located measurement candidates before resolving any claim."""
from dataclasses import replace

from adaptive_document_agent.models.summary import SummaryWitness

from .calendar_claims import _MONTH_NUMBER, _MONTH_YEAR, literal_calendar_dates, normalized_chinese_dates
from .relation_spans import keys, occurrences as mentions
from .summary_ranges import line_bounds, span
from .summary_value_spans import common_subject, identity, occurrences


def calendar_coordinates(text):
    """Period labels alone cannot distinguish different closes within a year."""
    raw = normalized_chinese_dates(text)
    return (literal_calendar_dates(raw),
            tuple((m['year'], _MONTH_NUMBER[m['month'].casefold()]) for m in _MONTH_YEAR.finditer(raw)))


def _shift(point, offset):
    def shift(pair):
        return tuple(pos + offset for pos in pair) if pair else None

    return replace(point, start=point.start + offset, end=point.end + offset,
                   sentence_start=point.sentence_start + offset, sentence_end=point.sentence_end + offset,
                   period_span=shift(point.period_span), forecast_span=shift(point.forecast_span))


def candidate_points(source, bare, scope):
    """Match inside the passage. The parent can veto a cut, never supply a missing operand."""
    if not scope:
        yield from occurrences(source, bare)
        return
    complete = {(v.start, v.end): v for v in occurrences(source, bare)
                if scope.start <= v.start and v.end <= scope.end}
    for measured in occurrences(scope.text, bare):
        point = _shift(measured, scope.start)
        owner = complete.get((point.start, point.end))
        if not owner or owner.forecast_conflict:
            continue
        if (owner.quantity, owner.basis, owner.periods, owner.period_span, owner.forecast_span) != (
                point.quantity, point.basis, point.periods, point.period_span, point.forecast_span):
            continue
        yield point


def _qualified_subject(source, point, subject):
    """Bind a full name, including possessive modifiers, inside this operand.

    A repeated abbreviated head alone cannot authorize extra qualifications.
    The complete corresponding phrase must occur together before this amount.
    """
    visible, original = common_subject(subject, point.before)
    if not visible or identity(visible) != identity(subject):
        return None
    positions = list(mentions(point.before, keys(original)))
    if len(positions) != 1:
        return None
    hit, = positions
    offset = point.start - len(point.before)
    return span(source, offset + hit.start, offset + hit.end)


def prose_witness(source, point, subject, scope, visible):
    """Use the physical statement and the local operand, including shared predicates."""
    text = source[point.sentence_start:point.sentence_end]
    left = point.sentence_start + len(text) - len(text.lstrip())
    right = point.sentence_end - len(text) + len(text.rstrip())
    statement = span(source, left, right)
    positions = list(mentions(statement.text, keys(subject)))
    if not positions:
        return None
    # Prefer the current amount's own clause. A shared subject is acceptable
    # only if its source is unambiguous in this same statement.
    local = [hit for hit in positions if point.start-len(point.before) <= left+hit.start
             and left+hit.end <= point.start]
    hits = local or positions
    if len(hits) != 1 and scope:
        return None
    hit = hits[-1]
    qualified = None
    if identity(visible) != identity(subject):
        qualified = _qualified_subject(source, point, visible)
        if scope and not qualified:
            return None
    return SummaryWitness(statement=statement,
        subject=span(source, left+hit.start, left+hit.end), qualified_subject=qualified,
        period=span(source, *point.period_span) if point.period_span else None,
        forecast=span(source, *point.forecast_span) if point.forecast_span else None)


def supports_legacy_reference(link, witness, source, first, line, point):
    """Historical locators must identify a real operand of this same observation.

    A wrapped subject, explicit period or forecast cue may precede the amount.
    Unrelated lines and neighbouring sentences cannot authorize that amount.
    """
    if link.source_line == line:
        return True
    parts = (witness.subject, witness.period, witness.forecast, span(source, point.start, point.end))
    return any(a <= link.source_line <= b for a, b in
               (line_bounds(source, first, part) for part in parts if part is not None))
