"""Bind a reported rebound to its measured interval and any coordinated growth clause."""
import re
from dataclasses import replace
from decimal import Decimal

from adaptive_document_agent.document_model.series import canonical_series_partition_key
from adaptive_document_agent.services.relation_spans import keys

from .change_evidence import _cut
from .change_series import _series_rows
from .exhibit_changes import _rows
from .exhibit_level_evidence import checked_level, printed_levels
from .exhibit_periods import comparison_periods, mentions
from .exhibit_physical_row import verify_source_cell


_GROWTH = re.compile(
    r"(?:(?:significantly|substantially|sharply|strongly|slightly|modestly)\b\s*)?"
    r"(?:,\s*(?:rising|increasing|growing)\s+)?"
    r"(?:by\s+(?P<rate>\d+(?:\.\d+)?)\s*%\s+)?from", re.I)
_CONTINUED = re.compile(r"\s*,?\s*and\s+(?:further\s+)?(?:increased|rose|grew)\b", re.I)


def _check_pair(clause, rows, coordinates, observations, pages):
    """Keep two source levels, their optional printed rate and both dates together."""
    periods = comparison_periods(clause, rows, pages)
    amounts = printed_levels(clause, [p.source for p in periods])
    if (len(periods) != 2 or len(amounts) != 2 or not all(p.closing for p in periods)
            or any(row.validation_status != "valid" or row.anomaly_notes or row.value is None
                   or row.normalized_value not in (None, row.value) for row in rows)
            or canonical_series_partition_key(rows[0]) != canonical_series_partition_key(rows[1])
            or not _series_rows(periods, rows, coordinates, observations, pages)
            or not 0 < rows[0].value < rows[1].value):
        raise ValueError("A reported recovery requires a verified rising pair")
    opening = _GROWTH.fullmatch(clause.text[:amounts[0].start-clause.start].strip())
    if not opening:
        raise ValueError("The growth predicate must lead directly to the reported levels")
    if opening["rate"]:
        rate = Decimal(opening["rate"])
        first, last = (Decimal(str(row.value)) for row in rows)
        tolerance = Decimal(5).scaleb(rate.as_tuple().exponent-1)
        if rate <= 0 or abs((last-first)*100 - rate*first) > tolerance*first:
            raise ValueError("Reported growth rate disagrees with the displayed endpoints")
    for row, amount, period in zip(rows, amounts, periods, strict=True):
        if (not row.table_id or row.row_id is None or row.row_id < 0 or row.column_id is None or row.column_id <= 0
                or len(row.evidence) != 1 or row.evidence[0].table_id != row.table_id
                or row.evidence[0].text.strip() != row.raw_value
                or keys(row.evidence[0].row_label or "") != keys(row.metric_original)):
            raise ValueError("Missing original evidence for the reported growth amount")
        verify_source_cell(row, pages)
        checked_level(amount, row, False)
        unit_window = clause.text[amount.end-clause.start:period.source.start-clause.start]
        if keys(unit_window) not in {("for", "the"), ("in",), ("as", "of"), ("on",)}:
            raise ValueError("Growth amount is detached from its source period")
    if (keys(clause.text[periods[0].source.end-clause.start:amounts[1].start-clause.start]) != ("to",)
            or clause.text[periods[1].source.end-clause.start:].strip() not in {"", ","}):
        raise ValueError("An intervening claim breaks the growth comparison")


def verify_recovery(causal, owner, rows, coordinates, observations, pages):
    """A shared cause may span a second interval only with its own verifiable pair."""
    event, subject, marker = causal.event, causal.subject, causal.marker
    metric, stated = keys(rows[0].metric_original), keys(subject.text)
    if (not metric or subject.start != event.start
            or not (stated == metric or stated[1:] == metric and stated[0] in {"our", "the", "their", "its"})
            or event.text[subject.end-event.start:marker.start-event.start].strip()
            or marker.start < subject.end or causal.link.start < event.end):
        raise ValueError("The reported recovery must have its own unqualified subject")
    _check_pair(_cut(event, marker.end-event.start, len(event.text)), rows, coordinates, observations, pages)
    gap = _cut(causal.excerpt, event.end-causal.excerpt.start, causal.link.start-causal.excerpt.start)
    if gap.text.strip() in {"", ","}:
        return
    continuation = _CONTINUED.match(gap.text)
    if not continuation or re.search(r"\n\s*\n", gap.text):
        raise ValueError("A different event intervenes before the stated cause of recovery")
    clause = _cut(gap, continuation.end(), len(gap.text))
    dates = mentions(clause)
    if len(dates) != 2:
        raise ValueError("Incomplete coordinated growth interval")
    scope = " to ".join(d.label for d in dates)
    other = replace(owner, subject=rows[0].metric_original, scope=scope)
    companion, magnitude = _rows(other, coordinates, observations, "increase")
    if magnitude or scope == owner.scope or any(
            (row.table_id, row.row_id, row.unit, row.currency, row.unit_scale, row.raw_unit,
                row.entity, row.category_dimensions, row.ifrs_status)
            != (base.table_id, base.row_id, base.unit, base.currency, base.unit_scale, base.raw_unit,
                base.entity, base.category_dimensions, base.ifrs_status)
            for row, base in zip(companion, rows, strict=True)):
        raise ValueError("Coordinated growth needs the same measure and its own eligible observations")
    _check_pair(clause, companion, coordinates, observations, pages)
