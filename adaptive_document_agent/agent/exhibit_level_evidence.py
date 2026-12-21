"""Join a printed quantity to its own cell without borrowing digits from a date."""
from dataclasses import replace
from decimal import Decimal

from adaptive_document_agent.services.claim_facts import Reference, ReportedPeriod
from adaptive_document_agent.services.decision_units import FIGURE, _UNITS, figure_kind
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys

from .change_evidence import _amount, _cut
from .exhibit_causality import _direction_kind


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
