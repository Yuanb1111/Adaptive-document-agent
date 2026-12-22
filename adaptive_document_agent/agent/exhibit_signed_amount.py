"""Check an explicitly quantified contribution separately from the total it explains."""
from decimal import Decimal
import re

from adaptive_document_agent.document_model.series import canonical_series_partition_key
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys
from adaptive_document_agent.services.source_amount_literal import source_amount_literal

from .change_evidence import _amount
from .exhibit_breakdown import _component_row
from .exhibit_causality import require_fact_start
from .exhibit_link_coverage import verify_link_coverage
from .exhibit_physical_row import verify_source_cell


def _check_cell(row, page, table):
    if (not row.currency or row.unit != "currency" or row.unit_family != "currency"
            or row.validation_status != "valid" or row.anomaly_notes or row.fact_type != "reported_fact"
            or row.value is None or row.normalized_value not in (None, row.value)
            or row.normalized_unit not in (None, row.unit) or not source_amount_literal(row)
            or row.as_of_date not in (None, row.period) or row.period_end not in (None, row.period)
            or row.period_start is not None
            or row.table_id != table.table_id or row.row_id is None or not row.column_id
            or len(row.evidence) != 1 or table.column_periods.count(row.period) != 1
            or row.dimensions.get("table_context") != table.context_label):
        raise ValueError("Missing or inconsistent monetary observation in a reported contribution")
    verify_source_cell(row, [page])
    witness, = row.evidence
    if (witness.text != row.raw_value or witness.table_id != row.table_id
            or keys(witness.row_label or "") != keys(row.metric_original)
            or row.column_id >= len(table.headers) or witness.column_label != table.headers[row.column_id]):
        raise ValueError("The reported contribution lost its original cell witness")


def _component_pair(branch, rows, observations, pages):
    first, last = rows
    tables = [(p, t) for p in pages if p.page_number == branch.reason.page
              for t in getattr(p, "tables", ()) if t.table_id == first.table_id]
    if (len(tables) != 1 or first.row_id != last.row_id or first.column_id == last.column_id
            or canonical_series_partition_key(first) != canonical_series_partition_key(last)):
        raise ValueError("A quantified contribution needs one physical comparison table")
    page, table = tables[0]
    originals = [t for t in getattr(page, "raw_tables", ()) if t.table_id == first.table_id]
    if (len(originals) != 1 or not table.raw_cells
            or any(getattr(originals[0], k) != getattr(table, k)
                   for k in ("headers", "context_label", "raw_cells", "raw_header_lines", "raw_body_lines"))):
        raise ValueError("Missing or inconsistent original monetary table")
    for row in rows:
        _check_cell(row, page, table)
    index, cells = _component_row(table, keys(branch.measure.text), first.column_id)
    if index == first.row_id or keys(cells[0]) != keys(branch.measure.text):
        raise ValueError("The signed component must have its own named row")
    components = []
    for total in rows:
        matches = [(key, obs) for key, obs in observations.items() if obs.table_id == table.table_id
                   and obs.row_id == index and obs.column_id == total.column_id]
        if len(matches) != 1:
            raise ValueError("The signed component needs one observation per comparison column")
        (key, obs), = matches
        if (obs.id != key or obs.period != total.period or obs.period_type != total.period_type
                or obs.entity != total.entity or obs.currency != total.currency
                or obs.unit_scale != total.unit_scale or obs.raw_unit != total.raw_unit):
            raise ValueError("The component and total must have the same scope and units")
        _check_cell(obs, page, table)
        components.append(obs)
    a, b = components
    if canonical_series_partition_key(a) != canonical_series_partition_key(b):
        raise ValueError("The component changes reporting basis")
    return a, b


def _subject_name(terms):
    return terms[1:] if terms[:1] in {("our",), ("the",)} else terms


def verify_signed_amount(causal, rows, amounts, observations, pages, proof):
    """Bind a forward monetary comparison and its selected direct component delta."""
    if causal.graph.origin != "declared" or len(rows) != 2 or rows[0].unit != "currency":
        return
    branch = causal.graph.path(causal.graph.selected)[-1]
    if branch.parent or not branch.measure:
        return
    amount = _MONEY_QUANTITY.search(branch.reason.text)
    if not amount:
        left = branch.reason.text[:branch.measure.start-branch.reason.start]
        right = branch.reason.text[branch.measure.end-branch.reason.start:]
        if any(c.isdigit() for c in left + right):
            raise ValueError("Unverified quantity attached to a signed monetary measure")
        return
    if any(m["prefix"] and m["suffix"] for text in (causal.event.text, branch.reason.text)
           for m in _MONEY_QUANTITY.finditer(text)):
        raise ValueError("A reported amount must identify its currency only once")
    event, marker = causal.event, causal.marker
    require_fact_start(proof, event)
    verify_link_coverage(causal, proof)
    subject = _subject_name(keys(causal.subject.text))
    prefix = _subject_name(keys(event.text[:marker.start-event.start]))
    if (not subject or subject not in {keys(rows[0].metric_original), keys(rows[0].dimensions.get("table_context") or "")}
            or prefix not in (subject, (*subject, "further"))):
        raise ValueError("The monetary subject must name the original row or its table context")
    opening = event.text[marker.end-event.start:amounts[0].start-event.start].strip()
    change = re.fullmatch(r"(?:by\s+(\d+(?:\.\d+)?)\s*%\s+)?from", opening, re.I)
    if not change:
        raise ValueError("Unbound qualifier or rate on the monetary comparison")
    if change[1]:
        rate = Decimal(change[1])
        a, b = (Decimal(str(row.value)) for row in rows)
        tolerance = Decimal(5).scaleb(rate.as_tuple().exponent-1)
        if a <= 0 or rate <= 0 or abs(abs(b-a)*100 - rate*a) > tolerance*a:
            raise ValueError("Reported change rate disagrees with the original monetary cells")
    reason = branch.reason
    before = keys(reason.text[:amount.start()])
    if before[:1] in {("a",), ("an",), ("the",)}:
        before = before[1:]
    suffix = reason.text[branch.measure.end-reason.start:].strip()
    if (before != (branch.direction, "of") or suffix and suffix[0] not in ",.;"
            or any(c.isdigit() for c in suffix)
            or keys(reason.text[amount.end():branch.measure.start-reason.start]) != ("in",)):
        raise ValueError("The amount must belong directly to the signed measure")
    first, last = _component_pair(branch, rows, observations, pages)
    delta = Decimal(str(last.value)) - Decimal(str(first.value))
    if not delta or (delta > 0) != (branch.direction == "increase"):
        raise ValueError("The signed component contradicts its own displayed levels")
    _amount(reason, first, False, delta=abs(delta))
