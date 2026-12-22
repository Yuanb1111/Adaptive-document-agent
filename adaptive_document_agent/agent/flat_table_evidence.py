"""Prove an unsectioned table from the complete printed grid, never by proximity."""
from fractions import Fraction
import re

from adaptive_document_agent.extraction.normalizer import infer_unit_defaults
from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol
from adaptive_document_agent.services.relation_spans import keys
from adaptive_document_agent.services.source_amount_literal import source_amount_literal

from .exhibit_event_row import _calendar_headers


def _amount(raw):
    """Exact printed amount. Missing markers, malformed grouping and notes are not numbers."""
    text = (raw or "").strip()
    negative = text.startswith("(") and text.endswith(")")
    if negative:
        text = text[1:-1]
    if (len(text) > 80 or not re.fullmatch(r"[+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?", text)
            or negative and text[0] in "+-"):
        raise ValueError("Missing or ambiguous printed amount in the detail rows or total")
    value = Fraction(text.replace(",", ""))
    return -value if negative else value


def _check_header(table, page, block):
    """The physical periods and unit must immediately precede the first displayed row."""
    periods = table.column_periods[1:]
    if not periods or not all(periods) or len(set(periods)) != len(periods):
        raise ValueError("Expected one distinct period for each column")
    lines = [" ".join(line.split()) for line in page.text[:block.start].splitlines() if line.strip()]
    if len(lines) < 2 or not table.default_raw_unit or lines[-1] != table.default_raw_unit:
        raise ValueError("Missing physical unit above the complete table")
    # Literal column labels, or an independently proven shared calendar heading.
    depth = 2
    if lines[-2] != " ".join(periods):
        if len(lines) < 3:
            raise ValueError("Missing physical period header")
        header = keys(" ".join(lines[-3:-1]))
        _calendar_headers(periods, header, header, block)
        depth = 3
    if [" ".join(line.split()) for line in table.raw_header_lines[-depth:]] != lines[-depth:]:
        raise ValueError("Column periods and unit must match the original table header")
    defaults = infer_unit_defaults(lines[-1])
    currency = normalize_currency_symbol(defaults.currency)
    scale = defaults.scale or 1
    if (not currency or defaults.raw_unit != lines[-1] or defaults.unit != "currency"
            or table.default_unit != defaults.unit or table.positioned_percent_headers is not None
            or normalize_currency_symbol(table.default_currency) != currency or table.default_unit_scale != scale):
        raise ValueError("Unverified common unit or scale for the table")
    return currency, scale


def verify_flat_total(table, page, block, cells, observations):
    """Require a single complete additive body and independently reconcile every column."""
    rows = table.rows
    width = len(table.column_periods)
    if getattr(table, "raw_cells_include_headers", None) is not False:
        raise ValueError("A whole-table total requires a separate original body grid")
    # An extraction snapshot predates continuation stitching and later normalization.
    # Do not accept a different grid even if the edited columns still balance.
    if snapshots := getattr(page, "raw_tables", ()):
        originals = [t for t in snapshots if t.table_id == table.table_id]
        if len(originals) != 1 or any(getattr(originals[0], field) != getattr(table, field) for field in (
                "page", "raw_header_lines", "raw_body_lines", "raw_cells", "raw_cells_include_headers",
                "rows", "column_periods", "headers", "column_types", "column_currencies", "column_scales")):
            raise ValueError("The table disagrees with its original physical fragment")
    if (len(rows) < 3 or keys(rows[-1].cells[0]) != ("total",)
            or table.continued_from or table.continues_as
            or any(r.is_deduction or r.indent_level or r.is_section_header for r in rows)
            or len({keys(r.cells[0]) for r in rows}) != len(rows)):
        raise ValueError("Expected distinct detail rows and one closing whole-table total")
    if (table.raw_cells != [r.cells for r in rows]
            or any(len(field) != width for field in
                   (table.headers, table.column_types, table.column_currencies, table.column_scales))):
        raise ValueError("Incomplete or changed raw table grid")
    for row in rows:
        if row.column_periods and (len(row.column_periods) != width or any(
                p and p != table.column_periods[i] for i, p in enumerate(row.column_periods))):
            raise ValueError("Conflicting row and column periods")
    expected = [" ".join(" ".join(c or "" for c in r.cells).split()) for r in rows]
    printed = [" ".join(line.split()) for line in block.text.splitlines() if line.strip()]
    # A token match can stop before an extra decimal, footnote or column.
    if (page.text[:block.start].rsplit("\n", 1)[-1].strip()
            or page.text[block.end:].split("\n", 1)[0].strip()
            or printed != expected or expected != [" ".join(line.split()) for line in table.raw_body_lines]):
        raise ValueError("Unverified physical row boundaries")
    currency, scale = _check_header(table, page, block)
    if len(cells) != width - 1:
        raise ValueError("Missing displayed detail cell for a total column")
    for cell in cells:
        col = cell.column
        obs = observations[cell.observation]
        label = rows[obs.row_id].cells[0]
        if (table.column_types[col] != "amount" or table.column_scales[col] != scale
                or normalize_currency_symbol(table.column_currencies[col]) != currency
                or normalize_currency_symbol(obs.currency) != currency or obs.unit_scale != scale
                or obs.raw_unit != table.default_raw_unit or not source_amount_literal(obs)
                or obs.fact_type != "reported_fact" or obs.normalized_value not in (None, obs.value)
                or obs.metric_original != label or obs.row_operator != "additive"
                or obs.period_type != "balance_sheet_date" or obs.period_basis not in ("generic", "date")
                or obs.period_start is not None or cell.period not in (obs.as_of_date, obs.period_end)
                or obs.as_of_date not in (None, cell.period) or obs.period_end not in (None, cell.period)
                or not any(e.extraction_method == "digital_table" and e.page == table.page
                           and e.table_id == table.table_id and e.row_label == label
                           and e.column_label == table.headers[col] and e.text == cell.raw for e in obs.evidence)):
            raise ValueError("Unverified detail observation, unit or original column")
        if sum(_amount(r.cells[col]) for r in rows[:-1]) != _amount(cell.total_raw):
            raise ValueError(f"Printed detail amounts do not reconcile with total in column {col}")
