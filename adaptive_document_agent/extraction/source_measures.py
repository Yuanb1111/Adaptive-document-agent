"""Use aligned printed fields and units on composite ruled grids.

The raw cells and their reading coordinates never depend on analytical labels.
A missing column name cannot be borrowed from an adjacent measure.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
import re

from .normalizer import UnitDefaults, infer_unit_defaults
from .source_header_scope import _PERIOD_CELL, _UNIT_CELL

_MONEY = r"(?:RMB|CNY|HKD|USD|GBP|EUR|SGD|HK\$|US\$)"
_PER = re.compile(rf"(?i){_MONEY}\s*/\s*units?")
_COUNT = re.compile(r"(?i)units?(?:['’]000)?")
_QUALIFICATION = re.compile(r"(?i)\(?\s*(?:unaudited|audited)\s*\)?")
_TIME = re.compile(r"(?i)(?:year|period|quarter|fiscal year)(?:\s*/\s*period)?")
_TOTAL = re.compile(r"(?i)(?:(?:grand\s+|sub\s*)?total|合[計计]|[总總][計计])")


def _clean(value):
    return " ".join((value or "").split())


def _declaration(text):
    cell = text.strip('()（） ')
    return bool(_UNIT_CELL.fullmatch(cell) or _PER.fullmatch(cell) or _COUNT.fullmatch(cell)
                or re.fullmatch(rf"(?i){_MONEY}/|[%％]\s*\(\d+\)", text))


def aligned_column_unit(table, column: int | None) -> UnitDefaults | None:
    """A literal per-item price or scaled count overrides the sheet currency."""
    if not column or table.source_layout_status != "checked":
        return None
    parts = [_clean(row[column]) for row in table.raw_header_cells if column < len(row)]
    declared = []
    for i, value in enumerate(parts):
        unit = value.strip("()（） ")
        if i and unit.casefold() in ("unit", "units") and re.fullmatch(rf"(?i){_MONEY}/", parts[i-1]):
            unit = parts[i-1] + unit
        if _PER.fullmatch(unit):
            declared.append(replace(infer_unit_defaults(unit), scale=1.0))
        elif _COUNT.fullmatch(unit):
            declared.append(UnitDefaults(unit="count", scale=1000.0 if unit.endswith("000") else 1.0, raw_unit=unit))
        elif _UNIT_CELL.fullmatch(unit) and infer_unit_defaults(unit).currency:
            money = infer_unit_defaults(unit)
            if money.scale:
                declared.append(money)
    if declared and all(d == declared[0] for d in declared):
        return declared[0]
    return None


def _label(text: str, role: str) -> str:
    if role == "percentage" and not re.search(r"[%％]", text):
        return text + " %"
    return text


def summary_fields(table) -> dict[int, str]:
    """Leaf totals beside individually dated columns are not another year.

    Require a contiguous run of distinct dates, followed by an explicit
    total. Never infer a multi-year period from the neighboring dates.
    """
    if table.source_layout_status != "checked":
        return {}
    rows = table.raw_header_cells
    width = len(table.headers)
    for i, row in enumerate(rows):
        if len(row) != width or any(r == i for r, _, _ in table.raw_header_spans):
            continue
        dates = []
        for cell in row[1:]:
            if not _PERIOD_CELL.fullmatch(_clean(cell)):
                break
            dates.append(_clean(cell))
        first = len(dates) + 1
        if (len(set(dates)) < 2 or first >= width or not _TOTAL.fullmatch(_clean(row[first]))
                or not all(table.column_periods[1:first])):
            continue
        names = {first: _clean(row[first])}
        for col in range(first+1, width):
            parts = [_clean(level[col]) for r, level in enumerate(rows)
                     if col < len(level) and level[col]
                     and not any(h == r and a <= col <= b for h, a, b in table.raw_header_spans)]
            text = " ".join(parts)
            if (re.fullmatch(r"(?i)(?:[%％]|percentage|share)(?:\s+of\s+[^%％]+)?|占比", text)
                    and not re.search(r"(?:19|20)\d{2}", text)):
                names[col] = text
        return names
    return {}


def apply_source_measures(table):
    if table.source_layout_status != "checked" or not table.raw_header_cells:
        return
    rows = table.raw_header_cells
    width = len(table.headers)
    if width < 3 or any(len(r) != width for r in rows):
        return
    last = rows[-1]
    for c, name in summary_fields(table).items():
        table.headers[c] = name
        table.column_periods[c] = None
        if c < len(table.column_audit_statuses):
            table.column_audit_statuses[c] = "unknown"
        if not _TOTAL.fullmatch(name):
            table.column_types[c] = "percentage"
            table.column_scales[c], table.column_currencies[c] = 1.0, None
    # A separately ruled unit line with a full named tier above it is
    # independent evidence of which record attributes are measurements.
    record = (table.source_record_grid and not any(table.column_periods) and len(rows) >= 2
              and all(_clean(v) for v in rows[-2]) and not last[0]
              and sum(bool(v) for v in last) >= 2
              and all(not v or _declaration(v) for v in last))
    # Store the same unit on the column and the observation. Otherwise the
    # page joiner can mistake a scaled volume column for an unscaled one.
    for c in range(1, width):
        unit = aligned_column_unit(table, c)
        if unit and table.column_types[c] not in {"percentage", "dimension", "reference"}:
            table.column_scales[c] = unit.scale
            table.column_currencies[c] = unit.currency
            if unit.unit == "count":
                table.column_types[c] = "count"
    if record:
        names = [" ".join(_clean(r[c]) for r in rows[:-1] if _clean(r[c])) for c in range(width)]
        if len({s.casefold() for s in names}) != width:
            return
        table.headers[0] = names[0]
        for c in range(1, width):
            if not last[c]:
                # A literal calendar attribute is a dimension. Descriptions
                # without units are kept as text, never as additional amounts.
                table.column_types[c] = "dimension" if _TIME.fullmatch(names[c]) else "reference"
                table.column_scales[c] = table.column_currencies[c] = None
            table.headers[c] = _label(names[c], table.column_types[c])
        _record_periods(table, names)
        return

    groups = [(r, a, b) for r, a, b in table.raw_header_spans
              if a < b and _PERIOD_CELL.fullmatch(_clean(rows[r][a]))]
    if (len(groups) < 2 or len({r for r, _, _ in groups}) != 1
            or sorted(c for _, a, b in groups for c in range(a,b+1)) != list(range(1,width))
            or not all(table.column_periods[1:])):
        return
    # Require named, independently printed measures within each dated group.
    # Ignore the units/assurance tier, even when a denominator wraps.
    for r, a, b in groups:
        fields = {}
        for c in range(a,b+1):
            parts = [_clean(level[c]) for level in rows[r+1:] if _clean(level[c])]
            if not any(_declaration(text) for text in parts):
                continue
            name = " ".join(s for s in parts if not _declaration(s) and not _QUALIFICATION.fullmatch(s))
            if name and re.search(r"[^\W\d_]", name) and not re.search(r"(?:19|20)\d{2}", name):
                fields[c] = re.sub(r"\s*/\s*", "/", name)
        role_count = Counter(table.column_types[a:b+1])
        if len(set(fields.values())) < 2 and not any(role_count[table.column_types[c]] > 1 for c in fields):
            continue
        for c, name in fields.items():
            if table.column_types[c] not in {"dimension", "reference"}:
                table.headers[c] = _label(name, table.column_types[c])


def _record_periods(table, names):
    """Date attributes in rows are distinct from a reporting period in a header."""
    columns = [c for c, name in enumerate(names) if _TIME.fullmatch(name)]
    if len(columns) > 1:
        return
    period = None
    for row in table.rows:
        if len(row.cells) != len(names):
            continue
        if columns:
            text = _clean(row.cells[columns[0]])
            period = text if _PERIOD_CELL.fullmatch(text) else None
        elif not any(row.cells[1:]):
            text = re.sub(r"(?i)^for\s+", "", _clean(row.cells[0]))
            period = text if _PERIOD_CELL.fullmatch(text) else None
            continue
        if period:
            row.column_periods = [period if role not in {"label", "dimension", "reference"} else None
                                  for role in table.column_types]


def continue_record_period(parent, following):
    """Continue an open dated section across an identical, untitled repeated grid."""
    if (not parent.source_record_grid or not following.source_record_grid
            or parent.raw_header_cells != following.raw_header_cells
            or parent.headers != following.headers or following.table_title or following.raw_context_lines
            or any(_TIME.fullmatch(name) for name in parent.headers) or not parent.rows):
        return
    previous = parent.rows[-1]
    if (previous.page + 1 != following.page or not any(previous.column_periods)
            or previous.alignment_status == "ambiguous"):
        return
    # A competing caption, time attribute, broken alignment or a new heading
    # ends the scope. Keep the earlier printed heading in the combined grid.
    for row in following.rows:
        if (not any(row.cells[1:]) or any(row.column_periods)
                or row.alignment_status == "ambiguous"):
            break
        row.column_periods = list(previous.column_periods)


def record_labels(table) -> dict[int, str]:
    """Recover a wrapped record name only for repeated complete time blocks.

    A second, non-metric strip must identify the start of *each* block and
    stay blank for the remainder. Never use row numbers to resolve duplicates.
    """
    if table.source_layout_status != "checked" or not table.source_record_grid:
        return {}
    dates = [i for i, (name, role) in enumerate(zip(table.headers, table.column_types))
             if role == "dimension" and _TIME.fullmatch(name)]
    if len(dates) != 1 or dates[0] < 2 or not table.rows:
        return {}
    c = dates[0]
    if not all(len(row.cells)>c and _PERIOD_CELL.fullmatch(_clean(row.cells[c]))
               and any(row.column_periods) for row in table.rows):
        return {}
    boundaries = [i for i, row in enumerate(table.rows) if any(row.cells[1:c])]
    if len(boundaries) < 2 or boundaries[0] != 0:
        return {}
    result, sequence = {}, None
    for start, end in zip(boundaries, [*boundaries[1:],len(table.rows)]):
        rows = table.rows[start:end]
        periods = [_clean(r.cells[c]) for r in rows]
        if (len(periods) < 2 or len(set(periods)) != len(periods)
                or (sequence and periods != sequence) or not rows[0].cells[0]
                or len({r.page for r in rows}) != 1):
            return {}
        sequence = periods
        name = " ".join(_clean(row.cells[0]) for row in rows if row.cells[0])
        result.update(dict.fromkeys(range(start,end),name))
    return result
