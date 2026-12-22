"""Bind amounts in a latest-first comparison's intervening breakdown to their own cells."""
import re

from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol
from adaptive_document_agent.services.relation_spans import keys

from .change_evidence import _cut
from .exhibit_level_evidence import checked_level
from .exhibit_physical_row import verify_printed_row


def _components(bridge):
    """Every word between the list opener and the change must have a literal role."""
    opener = re.match(r"\s*,?\s*(?:consisting\s+of|including|comprising)\s+", bridge.text, re.I)
    if not opener:
        if any(c.isdigit() for c in bridge.text):
            raise ValueError("Unexpected amount between the date and the change")
        return
    cursor = opener.end()
    for i, match in enumerate(_MONEY_QUANTITY.finditer(bridge.text, cursor)):
        terms = keys(bridge.text[cursor:match.start()])
        if i:
            if terms[:1] not in {(",",), ("and",)}:
                raise ValueError("Missing separator between component amounts")
            terms = terms[2:] if terms[:2] == (",", "and") else terms[1:]
        if len(terms) < 2 or terms[-1] != "of" or not any(t.isalpha() for t in terms[:-1]):
            raise ValueError("Each amount must follow its literal component name")
        yield terms[:-1], _cut(bridge, *match.span())
        cursor = match.end()
    if cursor == opener.end() or not re.fullmatch(
            r"\s*,\s*(?:(?:which\s+(?:represented|represents|was|is)|representing)\s+)?(?:an?\s+)?",
            bridge.text[cursor:], re.I):
        raise ValueError("Missing component amount or unbound text after a breakdown")


def _component_row(table, label, column):
    labels = {label, ("total", *label)}
    # A heading with no cells is not a second measurement. Never choose
    # between two populated rows by searching for the desired number.
    matches = [(i, r) for i, r in enumerate(table.rows)
               if r.cells and keys(r.cells[0] or "") in labels and any(r.cells[1:])]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous labeled component in the comparison table")
    index, row = matches[0]
    if len(row.cells) != len(table.column_periods) or not row.cells[column]:
        raise ValueError("Unverified physical component row")
    return index, row.cells


def _check_observation(observations, latest, index, cells, amount, page):
    column = latest.column_id
    matches = [(oid, row) for oid, row in observations.items()
               if row.table_id == latest.table_id and row.row_id == index and row.column_id == column]
    if len(matches) != 1 or index == latest.row_id:
        raise ValueError("A component requires its own unique observation")
    oid, row = matches[0]
    if (oid != row.id or row.validation_status != "valid" or row.anomaly_notes
            or row.period != latest.period or row.period_type != latest.period_type
            or row.as_of_date not in (None, latest.period) or row.period_end not in (None, latest.period)
            or row.raw_value != cells[column] or row.normalized_value not in (None, row.value)
            or (row.currency, row.unit, row.raw_unit, row.unit_scale) !=
               (latest.currency, latest.unit, latest.raw_unit, latest.unit_scale)
            or len(row.evidence) != 1):
        raise ValueError("Component date, amount or unit differs from the comparison column")
    proof, = row.evidence
    label = keys(cells[0])
    # In a sectioned table the physical label may be retained as the category.
    if (proof.page != page or proof.table_id != latest.table_id or proof.text.strip() != cells[column]
            or keys(proof.row_label or "") != label
            or proof.column_label not in (latest.period, f"column_{column + 1}")
            or not (keys(row.metric_original) == label or
                    (label == ("total", *keys(row.metric_original))
                     and keys(row.category_dimensions.get("category", "")) == label))):
        raise ValueError("Detached or relabeled component evidence")
    checked_level(amount, row, False)


def verify_breakdown(event, dates, marker, latest, observations, pages):
    """Verify the components independently. The list supplies no arithmetic formula."""
    bridge = _cut(event, dates[0].source.end-event.start, marker.start-event.start)
    parts = list(_components(bridge))
    if not parts:
        return
    candidates = [(p, t) for p in pages if p.page_number == event.page
                  for t in getattr(p, "tables", ()) if t.table_id == latest.table_id]
    if len(candidates) != 1 or not latest.table_id or not latest.currency or not latest.raw_unit:
        raise ValueError("A reported breakdown needs its original comparison table")
    page, table = candidates[0]
    col = latest.column_id
    periods = table.column_periods
    if (table.page != event.page or not col or not 0 < col < len(periods)
            or periods[col] != latest.period or periods.count(latest.period) != 1
            or dates[0].label != latest.period or not dates[0].closing
            or any(fields and len(fields) != len(periods) for fields in
                   (table.column_types, table.column_scales, table.column_currencies))
            or table.column_types and table.column_types[col] != "amount"
            or table.column_scales and table.column_scales[col] != latest.unit_scale
            or table.column_currencies and normalize_currency_symbol(table.column_currencies[col])
                != normalize_currency_symbol(latest.currency)):
        raise ValueError("The breakdown must use the same dated monetary column")
    seen = set()
    for label, amount in parts:
        index, cells = _component_row(table, label, col)
        if index in seen:
            raise ValueError("Repeated original component row")
        verify_printed_row(page, table, index)
        seen.add(index)
        _check_observation(observations, latest, index, cells, amount, event.page)
