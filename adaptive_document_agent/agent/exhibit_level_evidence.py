"""Join a printed quantity to its own cell without borrowing digits from a date."""
from dataclasses import replace
from decimal import Decimal
import re

from adaptive_document_agent.document_model.series import canonical_series_partition_key
from adaptive_document_agent.services.claim_facts import Reference, ReportedPeriod
from adaptive_document_agent.services.decision_units import FIGURE, _UNITS, figure_kind
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys, occurrences, original

from .change_evidence import _amount, _cut, _level_value
from .exhibit_causality import CausalEvidence, _direction_kind, require_fact_start
from .exhibit_physical_row import verify_source_cell


def printed_levels(event: Reference, dates: list[Reference]) -> list[Reference]:
    """Prefer the scaled money series over a percentage delta. Keep unit-bearing scalars intact."""
    amounts = [_cut(event, *m.span()) for m in _MONEY_QUANTITY.finditer(event.text)]
    if amounts:
        return amounts
    return [_cut(event, *m.span()) for m in FIGURE.finditer(event.text)
            if not any(d.start < event.start + m.end() and event.start + m.start() < d.end for d in dates)
            and figure_kind(m) in _UNITS]


def checked_level(amount: Reference, row, magnitude: bool) -> Reference:
    """Verify raw spelling, typed unit and normalized value at the same printed level."""
    if _MONEY_QUANTITY.fullmatch(amount.text):
        value = _amount(amount, row, magnitude)
        if value is None:
            raise ValueError("Missing monetary endpoint")
        return value
    printed = FIGURE.fullmatch(amount.text)
    cell = FIGURE.fullmatch(row.raw_value.strip())
    if (not printed or not cell or row.unit not in _UNITS or printed["currency"] or cell["currency"]
            or row.currency or row.unit_scale != 1 or figure_kind(printed) != row.unit
            or figure_kind(cell) not in (None, row.unit) or cell["raw"] != printed["raw"]
            or row.raw_unit and row.raw_unit.strip().casefold() not in _UNITS[row.unit]
            or row.value is None or Decimal(cell["raw"].replace(",", "")) != Decimal(str(row.value))):
        raise ValueError("Printed quantity and unit do not match the displayed cell")
    return amount


def _ratio_cell(row, pages):
    """Corroborate a dimensionless value against its own physical coordinates."""
    if (not row.table_id or row.row_id is None or row.row_id < 0 or row.column_id is None or row.column_id <= 0
            or row.normalized_value not in (None, row.value)
            or row.normalized_unit not in (None, row.unit)
            or row.as_of_date not in (None, row.period)
            or row.period_end not in (None, row.period)
            or len(row.evidence) != 1):
        raise ValueError("Missing or inconsistent dimensionless cell coordinates")
    witness, = row.evidence
    if (witness.table_id != row.table_id or witness.text.strip() != row.raw_value.strip()
            or keys(witness.row_label or "") != keys(row.metric_original)
            or witness.column_label not in (row.period, f"column_{row.column_id + 1}")):
        raise ValueError("A dimensionless endpoint requires its own original cell evidence")
    verify_source_cell(row, pages)
    return witness.page, row.table_id, row.row_id


def dimensionless_subject(causal: CausalEvidence, path, proof: Reference) -> CausalEvidence:
    """Keep the declared label, but locate its full noun phrase in the same event."""
    event, subject, marker = causal.event, causal.subject, causal.marker
    if subject.start == event.start:
        return causal
    if (causal.graph.origin != "declared" or not causal.explicit_subject
            or not (proof.page == event.page == subject.page == marker.page)
            or not proof.start <= event.start < subject.start < subject.end < marker.start
            or not marker.start < marker.end <= event.end <= proof.end
            or proof.text[event.start-proof.start:event.end-proof.start] != event.text):
        raise ValueError("A bare comparison requires a local, explicitly named subject")
    name = keys(subject.text)
    prefix = event.text[:subject.start-event.start]
    gap = event.text[subject.end-event.start:marker.start-event.start]
    # A third-person possessor needs an antecedent. A short label cannot select one.
    if (keys(causal.explicit_subject) != name or any(keys(row.metric_original) != name for row in path)
            or [original(event, hit) for hit in occurrences(event.text, name)] != [subject]
            or prefix.rstrip().casefold() not in {"our", "the"} or not prefix[-1].isspace() or not gap.isspace()):
        raise ValueError("A bare comparison requires the complete source subject before its direction")
    from .exhibit_graph import validate_graph
    full = _cut(event, 0, subject.end-event.start)
    validate_graph(causal.graph, causal.excerpt, causal.anchor, full)
    return replace(causal, subject=full)


def dimensionless_pair(causal, path, periods, pages, proof):
    """A bare decimal needs a complete, named pair of unitless table levels."""
    event, subject, marker = causal.event, causal.subject, causal.marker
    require_fact_start(proof, event)
    if causal.graph.origin == "declared":
        from .exhibit_link_coverage import verify_link_coverage
        verify_link_coverage(causal, proof)
    name = keys(path[0].metric_original)
    stated = keys(subject.text)
    if (len(path) != 2 or len(periods) != 2 or not name
            or not (stated == name or stated[1:] == name and stated[0] in {"our", "the", "its", "their"})
            or keys(event.text[:marker.start-event.start]) != stated
            or subject.start != event.start or not subject.end <= marker.start
            or canonical_series_partition_key(path[0]) != canonical_series_partition_key(path[1])
            or _ratio_cell(path[0], pages) != _ratio_cell(path[1], pages)
            or path[0].column_id == path[1].column_id):
        raise ValueError("Bare levels require one exact named dimensionless comparison")
    amounts = []
    cursor = marker.end
    for link, period, row in zip(("from", "to"), periods, path, strict=True):
        if (row.unit != "multiple" or row.unit_family not in {"multiple", "generic"}
                or row.currency or row.unit_scale != 1
                or row.raw_unit and row.raw_unit.strip().casefold() not in _UNITS["multiple"]
                or row.validation_status != "valid" or row.anomaly_notes
                or not re.fullmatch(r"[0-9]+\.[0-9]+", row.raw_value.strip())):
            raise ValueError("Bare levels require unambiguous, unscaled decimal multiple cells")
        window = _cut(event, cursor-event.start, period.source.start-event.start)
        amount = _level_value(window, row, False)
        if (not amount or window.text[:amount.start-window.start].strip().casefold() != link
                or " ".join(window.text[amount.end-window.start:].casefold().split())
                not in {"as of", "as at", "on", "at", "for the"}):
            raise ValueError("Each bare decimal must be attached to its own dated endpoint")
        amounts.append(amount)
        cursor = period.source.end
    if event.text[cursor-event.start:].strip() not in {"", ".", ","}:
        raise ValueError("Unexpected material after a dimensionless comparison")
    return amounts


def check_level_window(event: Reference, start: int, amount: Reference, date: Reference, link: str) -> None:
    """A measured level must be local to the selected predicate and calendar expression."""
    before = keys(event.text[start-event.start:amount.start-event.start])
    if not start <= amount.start < amount.end <= date.start or before[-1:] != (link,):
        raise ValueError("Each dated level needs its own ordered source amount")
    if _MONEY_QUANTITY.fullmatch(amount.text):
        # Monetary series may start with a separately printed percentage delta.
        return
    after = keys(event.text[amount.end-event.start:date.start-event.start])
    # A chained level can repeat the direction but cannot change the measure.
    if (any(word not in {",", "and", "further"} and not _direction_kind(word) for word in before[:-1])
            or after not in {("in",), ("in", "the"), ("for",), ("for", "the"),
                             ("as", "of"), ("as", "at"), ("on",), ("at",)}):
        raise ValueError("The measured level does not belong to its stated period")


def bind_single_level(period: ReportedPeriod, causal, observations) -> ReportedPeriod:
    """An explicit closing level can support one period. It never supplies an unstated baseline."""
    endpoint = period.endpoint
    row = observations[endpoint.observation]
    event, date = causal.event, endpoint.source_period
    amounts = printed_levels(event, [date])
    if not amounts:
        remaining = event.text[:date.start-event.start] + event.text[date.end-event.start:]
        if (keys(causal.subject.text) != keys(row.metric_original)
                or any(c.isdigit() for c in remaining)):
            raise ValueError("Missing verifiable quantity for the named observation")
        return period
    if len(amounts) != 1:
        raise ValueError("A single observation needs an unambiguous printed level")
    amount, = amounts
    check_level_window(event, causal.marker.end, amount, date, "to")
    value = checked_level(amount, row, False)
    return replace(period, endpoint=replace(endpoint, source_amount=value))
