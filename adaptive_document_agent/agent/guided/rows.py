"""Construct a finite set of physical row choices. A model cannot author their values."""
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from math import isclose
import re

from adaptive_document_agent.extraction.numeric_parser import parse_number
from adaptive_document_agent.extraction.period_header_geometry import conflicting_period_header
from adaptive_document_agent.models import Observation
from .grid_selection import grid_conflict
from .printed_markers import MarkerRow, attach_markers


def _unit(o):
    if o.unit_family == "currency" and o.currency and o.raw_unit and o.unit_scale:
        names = {"RMB": "人民币", "CNY": "人民币", "HKD": "港元", "USD": "美元"}
        scales = {1: "", 1000: "千", 1_000_000: "百万", 1_000_000_000: "十亿"}
        if o.unit_scale in scales:
            if o.currency in {"CNY", "RMB"}:
                return "人民币" + scales[o.unit_scale] + "元"
            return scales[o.unit_scale] + names.get(o.currency, o.currency)
    if o.unit_family == "percentage" and "%" in (o.raw_unit or o.raw_value):
        return "%"
    if o.unit_family == "multiple" and o.raw_unit:
        return o.raw_unit
    return ""


def _period_type(period):
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
        return "closing"
    match = re.fullmatch(r"(FY|[1-9]M|1[01]M|H[12]|Q[1-4])\s?\d{4}", period)
    return match[1] if match else ""


def period_label(o, end=None):
    period = o.period
    year = period[-4:]
    verified = end and end.startswith(year + "-")
    if period.startswith("FY"):
        return year + ("年" if verified and end.endswith("-12-31") else "财年")
    if period.startswith("6M"):
        if verified:
            return year + ("年上半年" if end.endswith("-06-30") else "年中期")
        return year + "年六个月"
    if match := re.fullmatch(r"([1-9]|1[01])M\s?\d{4}", period):
        length = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一")[int(match[1])-1]
        return year + "年" + length + "个月"
    return period


@dataclass(frozen=True)
class SourceRow:
    id: str
    page: int
    cells: tuple[Observation, ...]
    source: str

    @property
    def signature(self):
        return self.page, self.source, tuple((o.period, o.audited_status, o.currency, o.unit_scale,
                                              o.unit_family, _unit(o)) for o in self.cells)

    @property
    def chartable(self):
        return len({_period_type(o.period) for o in self.cells}) == 1

    @property
    def unit(self):
        return _unit(self.cells[0])

    def catalog(self):
        return dict(row=self.id, page=self.page, table=self.source,
                    series=self.cells[0].evidence[0].row_label or self.cells[0].metric_original,
                    context=self.cells[0].source_table, unit=self.unit, chartable=self.chartable,
                    periods=[o.period for o in self.cells], raw=[o.raw_value for o in self.cells],
                    assurance=[o.audited_status for o in self.cells])

    def values(self):
        return [parse_number(o.raw_value).value for o in self.cells]


def signed_order(row):
    """Compare adjacent signed values in print order, without assigning business meaning."""
    if not row.chartable:
        return None
    values = []
    for cell in row.cells:
        raw = cell.raw_value.strip()
        if raw.startswith("(") and raw.endswith(")"):
            raw = "-" + raw[1:-1]
        if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", raw):
            return None
        number = Decimal(raw.replace(",", ""))
        parsed = parse_number(cell.raw_value)
        if not parsed or Decimal(str(parsed.value)) != number:
            return None
        values.append(number)
    return "".join("<" if a < b else ">" if a > b else "=" for a, b in zip(values, values[1:]))


def _cell_matches(o, table, number, source):
    if (o.validation_status != "valid" or o.value is None or not o.evidence or not _unit(o)
            or not o.period or not _period_type(o.period) or not o.unit_scale
            or o.row_id is None or o.column_id is None
            or not 0 <= o.row_id < len(table.rows) or o.source_page != number):
        return False
    row = table.rows[o.row_id]
    evidence = o.evidence[0]
    if (row.page is not None and row.page != number or evidence.page != number
            or evidence.table_id != table.table_id or o.raw_value.strip() not in evidence.text):
        return False
    col = o.column_id
    periods = row.column_periods if any(row.column_periods or ()) else table.column_periods
    assurance = table.column_audit_statuses
    if (assurance and (not 0 < col < len(assurance) or assurance[col] != o.audited_status)
            or not assurance and o.audited_status != "unknown"):
        return False
    if (not 0 < col < len(row.cells) or col >= len(periods)
            or periods[col] != o.period or (row.cells[col] or "").strip() != o.raw_value.strip()
            or not o.raw_value.strip() or o.raw_value.strip() not in source):
        return False
    parsed = parse_number(o.raw_value)
    return bool(parsed and isclose(parsed.value * o.unit_scale, o.value, rel_tol=1e-10))


def row_choices(document, observations):
    """Never impute a dash, align different tables, or compare annual and interim flows."""
    tables = {(p.page_number, t.table_id): t for p in document.pages for t in p.tables
              if all(r.alignment_status == "resolved" for r in t.rows)
              and not conflicting_period_header(t.raw_header_lines, t.column_periods)}
    source = {p.page_number: p.text for p in document.pages}
    groups = defaultdict(list)
    verified = defaultdict(list)
    for o in observations:
        page, tid = o.source_page, o.effective_table_id
        table = tables.get((page, tid))
        if table and _cell_matches(o, table, page, source[page]):
            verified[(page, tid, o.row_id, o.column_id)].append(o)
            groups[(page, tid, o.row_id, o.unit_family, o.currency, o.unit_scale, _unit(o))].append(o)
    result = {}
    for group, cells in groups.items():
        cells.sort(key=lambda o: o.column_id)
        if len(cells) < 2 or len({o.period for o in cells}) != len(cells):
            continue
        page, tid = group[:2]
        by_basis = defaultdict(list)
        for o in cells:
            by_basis[_period_type(o.period)].append(o)
        options = [cells] if len(cells) <= 5 else []
        if len(by_basis) > 1 or not options:
            options += [v for v in by_basis.values() if 2 <= len(v) <= 5]
        for option in options:
            key = f"R{len(result)+1}"
            result[key] = SourceRow(key, page, tuple(option), tid)
    attach_markers(result, tables, source, verified)
    return result


def selected_rows(page, rows):
    return [rows[choice.row] for choice in page.rows]


def check_exhibit(section, page, rows, allowed):
    if getattr(page, "figure", None):
        if (not section.category_goal or section.visual not in {"auto", "chart"}
                or page.display != "chart" or page.rows):
            raise ValueError("A category chart must use one complete supplied comparison and no grid rows")
        return
    if page.display == "text":
        if page.rows:
            raise ValueError("Text pages have no rows")
        return
    if section.visual == "text" or not page.rows:
        raise ValueError("Use the requested display and include its source rows")
    if section.visual == "table" and page.display != "table":
        raise ValueError("A multi-line financial table is required here")
    if len({r.label for r in page.rows}) != len(page.rows):
        raise ValueError("Use distinct metric labels")
    if any(r.row not in rows or rows[r.row].page not in allowed for r in page.rows):
        raise ValueError("Select only supplied row IDs from grids. Passage IDs (P...) cannot supply "
                         "chart values. If no relevant grid exists, use text with a specific limitation.")
    chosen = selected_rows(page, rows)
    if all(isinstance(row, MarkerRow) for row in chosen):
        raise ValueError("Select a numeric row alongside printed table markers")
    if len({r.signature for r in chosen}) != 1:
        raise ValueError(grid_conflict(rows, allowed, chosen, page.display))
    if (len({r.id for r in chosen}) != len(chosen)
            or len({(c.row_id, c.column_id) for r in chosen for c in r.cells}) != sum(len(r.cells) for r in chosen)):
        raise ValueError("Rows must differ. Use each physical row and each cell only once in one original table.")
    if page.display == "chart" and (not all(r.chartable for r in chosen) or len(chosen) > 3):
        raise ValueError("Select up to three rows from one chartable grid with like periods. "
                         "Use the comparable subset for a chart or use display=table for the complete "
                         "annual and interim columns. Never combine different durations in one chart.")
