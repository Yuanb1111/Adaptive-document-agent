"""Physical column evidence for an interval shared by two complete source sentences."""
import re

from adaptive_document_agent.extraction.normalizer import infer_unit_defaults
from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS
from adaptive_document_agent.services.decision_units import _UNITS
from adaptive_document_agent.services.relation_spans import keys
from adaptive_document_agent.validation.flow_date_notation import _column_closing

from .brief_period_geometry import _DATE, _MONTHS
from .exhibit_physical_row import verify_printed_row


def _calendar_header(table, label, closings):
    """Only dates and durations may introduce this row. The name may start on the next line."""
    years = [(p or "")[-4:] for p in table.column_periods[1:]]
    lines = table.raw_header_lines
    positions = [i for i, line in enumerate(lines) if line.split() == years]
    if len(positions) != 1:
        raise ValueError("The printed years must identify all adjoining columns")
    position, = positions
    prefix = " ".join(lines[:position])
    continuation = " ".join(lines[position+1:]).split()
    dates = {(str(_MONTHS.index(m[1].capitalize())+1).zfill(2), m[2].zfill(2)) for m in _DATE.finditer(prefix)}
    actual = {tuple(closing.split("-")[1:]) for _, closing in closings}
    words = set(keys(_DATE.sub("", prefix)))
    calendar = {"for", "the", "and", "year", "years", "month", "months", "period", "periods",
                "indicated", "fiscal", "ended", "ending", ",", ":", *MONTH_COUNTS}
    if (not dates or dates != actual or words - calendar
            or continuation != label.split()[:len(continuation)]):
        raise ValueError("Unverified local unit, qualifier or date in the adjoining table header")


def _inherited_default(table, path):
    """Distinguish a carried table default from a unit printed over these cells."""
    label = table.rows[path[0].row_id].cells[0]
    unit = path[0].unit
    default = infer_unit_defaults(table.default_raw_unit or "")
    if (not table.default_currency or default.unit != "currency" or table.default_unit != default.unit
            or default.currency != table.default_currency or default.scale != table.default_unit_scale
            or not table.context_label or table.context_label != table.default_raw_unit
            or not label or not keys(label) or keys(label)[-1] not in _UNITS[unit]
            or any(r.source_table != table.context_label or r.dimensions.get("table_context") != table.context_label
                   for r in path)
            or any(c != default.currency for c in table.column_currencies[1:])
            or any(s != default.scale for s in table.column_scales[1:])):
        raise ValueError("An explicit or inconsistent column unit conflicts with the reported series")


def verify_adjoining_cells(path, pages, *, final_period=None):
    """Bind every printed level, including the start of the preceding comparison."""
    first = path[0]
    if (not first.table_id or first.row_id is None or first.row_id < 0 or len(first.evidence) != 1
            or first.unit not in _UNITS):
        raise ValueError("The adjoining statements need a physical row of measured levels")
    tables = [(p, t) for p in pages if p.page_number == first.evidence[0].page
              for t in getattr(p, "tables", ()) if t.table_id == first.table_id]
    if len(tables) != 1:
        raise ValueError("Missing or ambiguous adjoining source table")
    page, table = tables[0]
    copies = [t for t in getattr(page, "raw_tables", ()) if t.table_id == table.table_id]
    if len(copies) != 1 or any(getattr(table, k) != getattr(copies[0], k) for k in (
            "headers", "raw_cells", "raw_body_lines", "raw_header_lines", "default_currency",
            "default_unit_scale", "default_unit", "default_raw_unit", "context_label")):
        raise ValueError("The original and extracted adjoining table must agree")
    width = len(table.headers)
    if (not table.raw_cells or first.row_id >= len(table.rows)
            or any(len(field) != width for field in (table.column_types, table.column_periods,
                                                     table.column_scales, table.column_currencies))):
        raise ValueError("Incomplete original adjoining table")
    inherited = (table.default_currency or table.default_unit == "currency" or any(table.column_currencies[1:])
                 or any(v not in (None, 1) for v in table.column_scales[1:]))
    verify_printed_row(page, table, first.row_id, wrapped=True)
    if inherited:
        _inherited_default(table, path)
    elif (table.default_unit not in (None, first.unit) or table.default_unit_scale not in (None, 1)
          or table.default_raw_unit and table.default_raw_unit.casefold() not in _UNITS[first.unit]):
        raise ValueError("The original table default conflicts with the measured levels")
    cells = table.rows[first.row_id].cells
    calendar = {}
    for offset, row in enumerate(path):
        col = row.column_id
        duration, expected_close = "FY", None
        if final_period is not None and offset == len(path) - 1:
            if (final_period.endpoint.observation != row.id or final_period.endpoint.period != row.period
                    or not final_period.closing or not re.fullmatch(r"FY|[1-9]\d?M", final_period.basis)):
                raise ValueError("The final calendar column must belong to the verified observation")
            expected_close = final_period.closing
            if final_period.basis.endswith("M"):
                duration = int(final_period.basis[:-1])
        closing = _column_closing(row, duration, row.period[-4:], {page.page_number: page}, calendar)
        if (not col or not 0 < col < width or col != first.column_id + offset
                or not closing or expected_close and closing != expected_close
                or row.table_id != first.table_id or row.row_id != first.row_id
                or table.column_periods[col] != row.period or table.column_periods.count(row.period) != 1
                or table.column_types[col] != "amount" or row.dimensions.get("column_role", "amount") != "amount"
                or row.as_of_date is not None or row.period_start is not None
                or cells[0] != row.metric_original or cells[col] != row.raw_value
                or row.validation_status != "valid" or row.anomaly_notes or row.fact_type != "reported_fact"
                or row.unit_family != row.unit or row.normalized_unit not in (None, row.unit)
                or row.normalized_value not in (None, row.value) or len(row.evidence) != 1):
            raise ValueError("An adjoining level differs from its own displayed observation")
        proof, = row.evidence
        if (proof.table_id != table.table_id or proof.page != page.page_number
                or proof.text != cells[col] or proof.row_label != cells[0]
                or proof.column_label != table.headers[col] or proof.extraction_method != "digital_table"):
            raise ValueError("An adjoining level requires its original cell witness")
    _calendar_header(table, cells[0], calendar[page.page_number, table.table_id])
