"""Literal column and row axes. Positions alone never disambiguate two facts."""
from __future__ import annotations

from collections import Counter
import re

from .numeric_parser import parse_number
from .source_header_scope import _UNIT_CELL, _PERIOD_CELL
from .source_period_groups import REFERENCE_HEADER

_IDENTIFIER = re.compile(
    r"(?i)\b(?:registration|serial|reference|identification|record)\s+(?:number|no\.?)\b")


def _text(cell):
    return " ".join((cell or "").split())


def _unit(cell):
    return bool(_UNIT_CELL.fullmatch(_text(cell).strip("()（）")))


def _field(cell):
    value = _text(cell)
    if (not value or _unit(value) or _PERIOD_CELL.fullmatch(value)
            or re.search(r"(?i)\b(?:unaudited|audited|notes?|references?)\b|(?:19|20)\d{2}", value)
            or not re.search(r"[^\W\d_]", value)):
        return ""
    return value


def named_fields(header, width):
    """Read adjacent literal tiers above the last aligned field row.

    Keep years in column_periods, units in the role metadata, and caption
    text outside the field. Only opt in for distinct measured columns.
    """
    tiers = []
    for row in reversed(header):
        fields = [_field(row[c]) if c < len(row) else "" for c in range(1, width)]
        present = {field.casefold() for field in fields if field}
        if not present:
            if tiers:
                break
            continue
        if len(present) < 2 and not tiers:
            continue
        if len(present) < 2 and (sum(bool(f) for f in fields) > 1 or
                                 any(len(f.split()) > 2 or f.isupper() for f in fields)):
            break
        if tiers and any(f and not any(t[c] for t in tiers) for c, f in enumerate(fields)):
            break
        tiers.append(fields)
    return {c: " ".join(t[c-1] for t in reversed(tiers) if t[c-1])
            for c in range(1, width) if any(t[c-1] for t in tiers)}


def apply_fields(header, body, labels, periods, roles, currencies, scales):
    fields = named_fields(header, len(labels))
    # Only replace a generic role label where it would erase an actual
    # distinction between columns of the same measurement kind.
    counts = Counter((periods[c], roles[c]) for c in fields)
    for c, label in fields.items():
        if counts[periods[c], roles[c]] < 2 or roles[c] in {"dimension", "reference"}:
            continue
        if roles[c] == "percentage" and "%" not in label:
            label += " %"
        labels[c] = label
    for c in range(1, len(labels)):
        cells = [_text(row[c]) for row in header if c < len(row)]
        ref = next((cell for cell in cells if REFERENCE_HEADER.fullmatch(cell)), None)
        if ref and not any(_unit(cell) for cell in cells):
            labels[c], periods[c], roles[c] = ref, None, "reference"
            currencies[c] = scales[c] = None
    # A split calendar date is an attribute of a record. Its year is not
    # a quantity. Require explicit date headings and literal calendar data.
    text = " ".join(_text(x) for row in header for x in row if x)
    has_dates = bool(re.search(r"(?i)\bdate\b|日期", text))
    for c in range(1, len(labels)):
        if any(_unit(row[c]) for row in header if c < len(row)):
            continue
        values = [_text(row[c]) for row in body if c < len(row) and _text(row[c])]
        if not values:
            continue
        literal_years = all(re.fullmatch(r"(?:19|20)\d{2}", v) for v in values)
        date_column = any(re.search(r"(?i)\bdate\b|日期",_text(row[c]))
                          for row in header if c < len(row))
        split_date = c > 1 and any(len(row) > c and re.fullmatch(
            r"[A-Za-z]+\s+\d{1,2},?", _text(row[c-1])) for row in body)
        if not any(periods) and has_dates and literal_years and (date_column or split_date):
            roles[c] = "dimension"
            currencies[c] = scales[c] = None
        elif (_IDENTIFIER.search(fields.get(c, ""))
              or any(c < len(row) and _IDENTIFIER.search(_text(row[c])) for row in header)):
            roles[c] = "reference"
            currencies[c] = scales[c] = None


def mark_split_rows(table):
    """A numeric prefix followed by spillover into a text field is not a resolved grid."""
    if not table.raw_header_cells:
        return
    fields = named_fields(table.raw_header_cells, len(table.headers))
    for tier in table.raw_header_cells:
        units = {c for c, cell in enumerate(tier) if c and _unit(cell)}
        unlabelled = {c for c in units if not any(
            c < len(row) and _text(row[c]) for row in table.raw_header_cells if row is not tier)}
        # A named role such as Ratio is a valid header even when it is not
        # a measure name. A split grid instead has a truly blank top tier
        # and extra field names displaced relative to the numeric columns.
        if (len(units) >= 2 and not any(table.column_periods) and fields
                and unlabelled and fields.keys() - units
                and any(any(c < len(row.cells) and parse_number(row.cells[c])
                            for c in unlabelled) for row in table.rows)):
            from .source_header_scope import quarantine_header_rows
            quarantine_header_rows(table, "field names and the printed unit tier occupy different columns")
            return
    affected = 0
    for row in table.rows:
        for i, cell in enumerate(row.cells[1:-1], 1):
            if (i < len(table.column_types) and table.column_types[i] == "percentage"
                    and re.fullmatch(r"[-+]?\d+(?:\.\d+)?[%％]?\s+[^\W\d_]+", _text(cell))
                    and _text(row.cells[i+1]) and not parse_number(row.cells[i+1])):
                row.alignment_status = "ambiguous"
                affected += 1
                break
    if affected:
        table.warnings.append(f"Analytical column headers are unresolved: {affected} row(s) "
                              "have mixed numeric and narrative fields. Raw cells retained.")


_DATE_ROW = re.compile(
    r"(?i)^(?:(?:balance|balances|amounts?)\s+)?(?:as\s+)?(?:at|of|on)\s+"
    r"(?:[A-Za-z]+\s+\d{1,2},?\s+(?:19|20)\d{2}|\d{1,2}\s+[A-Za-z]+\s+(?:19|20)\d{2}"
    r"|(?:19|20)\d{2}-\d{2}-\d{2})\b"
)


def _record_fields(table, labels, values):
    """Keep the literal text fields of otherwise indistinguishable records.

    Two printed rows can have the same short label. Only use a separately
    headed, non-measure field present on every such row. No page number,
    position or synthetic suffix can resolve a conflict. This preserves the
    record's scope without inferring that the entities are different.
    """
    if table.source_layout_status != "checked" or not table.raw_header_cells:
        return {}
    records = {}
    for i, row in enumerate(table.rows):
        if labels[i] and values[i] and row.alignment_status == "resolved":
            records.setdefault(labels[i].casefold(), []).append(i)
    repeated = [group for group in records.values() if len(group) > 1]
    if not repeated:
        return {}
    axes = {}
    for c, name in enumerate(table.headers[1:], 1):
        header = [_text(row[c]) for row in table.raw_header_cells if c < len(row) and _text(row[c])]
        if (not name or name not in header or not _field(name) or table.headers.count(name) != 1
                or any(_unit(h) or REFERENCE_HEADER.fullmatch(h) for h in header)):
            continue
        cells = [_text(row.cells[c]) if c < len(row.cells) else "" for row in table.rows]
        if any(parse_number(cell) for cell in cells if cell):
            continue
        for group in repeated:
            texts = [cells[i] for i in group]
            if (len({s.casefold() for s in texts}) < 2
                    or not all(re.search(r"[^\W\d_]", s) and not _unit(s)
                               and not re.fullmatch(r"(?i)(?:n/?a|nil|see (above|below)|ditto)\.?", s)
                               for s in texts)):
                continue
            for i in group:
                axes.setdefault(i, {})[name] = cells[i]
    return axes


def row_axes(table):
    """Track printed boundaries of movement schedules and repeated breakdowns."""
    labels = [_text(r.cells[0]) if r.cells else "" for r in table.rows]
    values = [any(parse_number(cell) for cell in r.cells[1:]) for r in table.rows]
    anchors = [i for i, name in enumerate(labels) if _DATE_ROW.match(name)]
    axes = _record_fields(table, labels, values)
    if len(anchors) >= 2 and not any(table.column_periods):
        for start, end in zip(anchors, anchors[1:]):
            if labels[start] == labels[end] or table.rows[start].page != table.rows[end].page:
                continue
            for i in range(start+1, end):
                if values[i]:
                    axes.setdefault(i, {}).update(opening_row=labels[start], closing_row=labels[end])
    # A repeated "… to/by/of" heading qualifies the immediately preceding
    # measurement. A stand-alone heading cannot borrow arbitrary prior prose.
    parents = [i for i, name in enumerate(labels) if i and not values[i] and values[i-1]
               and table.rows[i-1].page == table.rows[i].page
               and table.rows[i-1].alignment_status == table.rows[i].alignment_status == "resolved"
               and re.search(r"(?i)\b(?:to|by|of|for)\s*[:：]?$", name)]
    counts = Counter(labels[i].casefold() for i in parents)
    for start in parents:
        if counts[labels[start].casefold()] < 2:
            continue
        for i in range(start+1, len(labels)):
            if not values[i] or table.rows[i].page != table.rows[start].page:
                break
            if i+1 in parents:
                break
            axes.setdefault(i, {})["breakdown_of"] = labels[start-1]
    return axes
