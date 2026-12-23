"""Join literal event coordinates to the period and column of the displayed measure."""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date
import re

from adaptive_document_agent.extraction.period_header_geometry import month_count
from adaptive_document_agent.services.claim_facts import ActivityBinding, ChangeEndpoint, Reference, ReportedPeriod
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys
from adaptive_document_agent.validation.flow_date_notation import _column_closing

from .change_evidence import _cut
from .change_series import _periods
from .chart_driver_periods import _coordinate
from .chart_operating_timing import _COORDINATE, reported_coordinates
from .exhibit_causality import locate
from .operating_evidence import _row_owner
from .source_context_periods import _OPENING_WINDOW


@dataclass(frozen=True)
class PeriodMention:
    source: Reference
    label: str
    closing: str | None

    @property
    def duration(self):
        if "-" in self.label:
            return None
        basis = "".join(self.label.upper().split())[:-4]
        return int(basis[:-1]) if basis.endswith("M") else basis or "FY"


def mentions(event):
    """Read the longest available period evidence before examining shorter labels.

    A year inside a date or an opening window cannot independently attest a year.
    """
    spans = [PeriodMention(p.source, p.label, p.closing) for p in _periods(event)]
    for match in _OPENING_WINDOW.finditer(event.text):
        months = month_count(match["count"].casefold())
        year = int(match["year"])
        closing = date(year, months, monthrange(year, months)[1]).isoformat()
        spans.append(PeriodMention(_cut(event, *match.span()), f"{months}M{year}", closing))
    amounts = [match.span() for match in _MONEY_QUANTITY.finditer(event.text)]
    for match in _COORDINATE.finditer(event.text.lower()):
        if any(start <= match.start() < end for start, end in amounts):
            continue
        span = _cut(event, *match.span())
        if any(p.source.start < span.end and span.start < p.source.end for p in spans):
            continue
        token = "".join(span.text.upper().split())
        if token.isdigit():
            previous = max((p.source.end for p in spans if p.source.end <= span.start), default=None)
            start = previous - event.start if previous is not None else 0
            before = event.text[start:match.start()]
            # Accept a single physical line wrap after a calendar preposition.
            # Normalize only this separator, never the evidence or its offsets.
            gap = before[len(before.rstrip()):]
            attached = gap and re.fullmatch(r"[ \t\u00a0]*(?:\r?\n[ \t\u00a0]*)?", gap)
            prefix = before.rstrip().casefold() + " " + token
            if not attached or reported_coordinates(prefix)[-1:] != [token]:
                raise ValueError("An isolated number does not establish a calendar year")
            spans.append(PeriodMention(span, "FY" + token, date(int(token), 12, 31).isoformat()))
        elif "-" in token:
            spans.append(PeriodMention(span, token, date.fromisoformat(token).isoformat()))
        else:
            spans.append(PeriodMention(span, token, None))
    return sorted(spans, key=lambda p: p.source.start)


def _label(row):
    label = "".join(row.period.upper().split())
    return "FY" + label if label.isdigit() else label


def _column(row, mention, pages):
    """A calendar expression needs the matching physical close, including the day."""
    page_map = {page.page_number: page for page in pages}
    cache = {}
    identity = _coordinate(row, page_map, cache)
    if not identity:
        raise ValueError("Inconsistent displayed period basis")
    axis, year = identity
    label = _label(row)
    if axis == "date":
        if mention.label != year:
            raise ValueError("A balance-sheet date cannot attest a flow period")
        return axis, year
    if mention.label != label:
        raise ValueError("Source period and selected observation have different reporting bases or years")
    closing = row.period_end
    basis = label[:-4]
    if basis == "FY" or basis.endswith("M"):
        duration = "FY" if basis == "FY" else int(basis[:-1])
        physical = _column_closing(row.model_copy(update={"period_end": None}), duration, year, page_map, cache)
        if physical and closing and closing != physical:
            raise ValueError("Reported end conflicts with the original column")
        # Retained text-only evidence may not include the table page. When a
        # physical column is available it must corroborate the date.
        has_column = row.column_id is not None or any(e.page in page_map for e in row.evidence)
        if mention.closing and row.table_id and has_column and page_map and not physical:
            raise ValueError("Missing closing date in the attributed table column")
        closing = physical or closing
    if closing and date.fromisoformat(closing).year != int(year):
        raise ValueError("Conflicting reporting year and closing date")
    if mention.closing and closing != mention.closing:
        raise ValueError("Calendar window is unsupported by the displayed closing date")
    return basis, closing


def comparison_periods(event, rows, pages):
    """Retain source order, even when the passage presents the closing level first."""
    result = []
    for mention in mentions(event):
        matches = [row for row in rows if _label(row) == mention.label]
        if len(matches) > 1:
            raise ValueError("A reporting period identifies multiple endpoints")
        if matches:
            row, = matches
            _, closing = _column(row, mention, pages)
            mention = PeriodMention(mention.source, row.period, closing)
        result.append(mention)
    return result


def bind_single_period(owner, plan, causal, coordinates, observations, pages):
    """Only the directed effect supplies the reporting period, never the explanation."""
    periods = mentions(causal.event)
    if len(periods) != 1:
        raise ValueError("One reporting period must belong to the selected effect")
    period, = periods
    oid, = _row_owner(owner.scope, coordinates, owner.subject, observations, plan)
    row = observations[oid]
    if row.id != oid or row.value is None or not row.raw_value:
        raise ValueError("Missing the original cell for this reporting period")
    basis, closing = _column(row, period, pages)
    endpoint = ChangeEndpoint(oid, row.period, row.raw_value, row.value, causal.subject, period.source, None)
    return ReportedPeriod(endpoint, basis, closing, row.table_id, row.row_id, row.column_id)


def bind_activity(activity, movement, resolved):
    """Validate both roles in an archived compound declaration without discarding either."""
    causal = resolved.causal
    if (activity.passage != movement.passage or keys(activity.display_subject) != keys(movement.display_subject)
            or keys(activity.source_subject) != keys(causal.subject.text)):
        raise ValueError("The activity and movement must have the same source and owner")
    span = locate(causal.reason, activity.source_activity)
    if not span.start <= causal.anchor.start < causal.anchor.end <= span.end:
        raise ValueError("The declared activity does not own this reason")
    # The timing field can list a range in chronological order while the
    # source reports the final level before the baseline. Compare roles,
    # retaining the two physical locations in the text.
    levels = resolved.levels or (resolved.period.endpoint,)
    endpoints = (levels[0], levels[-1]) if len(levels) > 1 else levels
    timing = Reference(0, 0, len(activity.timing), activity.timing)
    stated = mentions(timing)
    if (len(stated) != len(endpoints) or any(
            p.label != e.period or keys(p.source.text) != keys(e.source_period.text)
            for p, e in zip(stated, endpoints, strict=True))):
        raise ValueError("The activity must refer to the same reported endpoints")
    gaps = [timing.text[a.source.end:b.source.start] for a, b in zip(stated, stated[1:])]
    if (timing.text[:stated[0].source.start].strip() or timing.text[stated[-1].source.end:].strip()
            or any(keys(text) != ("to",) for text in gaps)):
        raise ValueError("Unbound qualifiers in the supplemental timing")
    return ActivityBinding(activity.passage, activity.display_subject, activity.source_subject,
                           activity.source_activity, activity.timing, span, tuple(e.source_period for e in endpoints))
