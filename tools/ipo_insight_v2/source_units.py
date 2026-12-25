"""Verify shared percentage headers against both the original PDF and observations.

This supplemental check never relabels a table or changes an extracted value.
"""
from decimal import Decimal
import re


def _box(word):
    return [round(word[k], 2) for k in ("x0", "top", "x1", "bottom")]


def _center(box):
    return (box[0]+box[2])/2


def _as_percent(text):
    number = re.fullmatch(r"(\()?([+-]?\d+(?:\.\d+)?)(\))?", text)
    if not number or bool(number[1]) != bool(number[3]) or (
            number[1] and number[2][0] in "+-"):
        return None
    value = Decimal(number[2])
    return -value if number[1] else value


def needs_percent_proof(table, column):
    values = (table.column_types, table.column_scales, table.column_currencies)
    return (not all(len(items) > column for items in values)
            or (values[0][column],values[1][column],values[2][column]) != ("percentage",1,None))


def _year_labels(table):
    n = len(table.headers)
    if n < 3 or not all(len(items) == n for items in (
            table.column_periods, table.column_types, table.column_scales, table.column_currencies)):
        return
    years = []
    for j, period in enumerate(table.column_periods[1:],1):
        parts = re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", period or "")
        if len(parts) != 1 or table.column_currencies[j] is not None:
            return
        label, kind, scale = table.headers[j], table.column_types[j], table.column_scales[j]
        if (label,kind,scale) not in (("%","percentage",1), (f"column_{j+1}","amount",None)):
            return
        years.append(parts[0])
    header = [s.strip() for s in table.raw_header_lines]
    if (table.default_currency or table.default_unit_scale not in (None,1)
            or table.default_unit not in (None,"percent") or table.default_raw_unit not in (None,"%")
            or table.unit_header not in (None,"%") or table.headers.count("%") > 1
            or header.count("%") != 1 or header.index("%") == 0
            or header[header.index("%")-1].split() != years):
        return
    if any(re.search(r"[$¥£€％%]|\b(?:USD|HKD|RMB|CNY|million|thousand|days|times)\b", s, re.I)
           for s in header if s != "%"):
        return
    return years


def _row_evidence(table, observations, lines, match_row):
    by_position = {}
    for obs in observations:
        key = obs.row_id, obs.column_id
        if (obs.table_id != table.table_id or obs.unit != "percent" or obs.unit_scale != 1
                or obs.raw_unit != "%" or obs.currency is not None or key in by_position):
            return
        by_position[key] = obs
    boxes, linked = [], []
    for i, row in enumerate(table.rows):
        if (len(row.cells) != len(table.headers) or row.alignment_status != "resolved"
                or row.page != table.rows[0].page or not row.cells[0]):
            return
        matches = match_row(lines, row.cells[0], row.cells[1:])
        if len(matches) != 1 or len(matches[0]) != len(table.headers)-1:
            return
        boxes.append(matches[0])
        for j, raw in enumerate(row.cells[1:],1):
            if raw in ("–","—","-","N/A"):
                continue
            obs = by_position.pop((i,j),None)
            if (not obs or obs.period != table.column_periods[j] or obs.raw_value != raw
                    or not raw or _as_percent(raw) != Decimal(str(obs.value))):
                return
            linked.append(obs)
    if (by_position or not linked or {o.column_id for o in linked} != set(range(1,len(table.headers)))):
        return
    return boxes, linked


def shared_percent_header(table, observations, lines, match_row):
    """A single centered percent glyph must span a consistent, uniquely aligned block."""
    years = _year_labels(table)
    if not years:
        return
    evidence = _row_evidence(table, observations, lines, match_row)
    if not evidence:
        return
    boxes, linked = evidence
    first = min(b[1] for row in boxes for b in row)
    candidates = []
    for i, year_line in enumerate(lines[:-1]):
        unit_line = lines[i+1]
        if [w["text"] for w in year_line] != years or [w["text"] for w in unit_line] != ["%"]:
            continue
        glyph = _box(unit_line[0])
        labels = [_box(w) for w in year_line]
        if glyph[3] >= first or max(b[3] for b in labels) > glyph[1]:
            continue
        centers = [_center(b) for b in labels]
        if (any(a[2] >= b[0] for a,b in zip(labels,labels[1:]))
                or abs(_center(glyph)-(centers[0]+centers[-1])/2) > 2):
            continue
        gaps = [b-a for a,b in zip(centers,centers[1:])]
        if any(abs(_center(box)-centers[j])*2 >= min(gaps[max(0,j-1):j+1])
               for row in boxes for j,box in enumerate(row)):
            continue
        # A second unit, numeric line or another table before this block
        # makes attribution unsafe, even if the glyph is centered.
        intervening = [w["text"] for line in lines[i+2:] for w in line if w["bottom"] < first]
        if any(re.search(r"[\d%％$¥£€]|\b(?:USD|HKD|RMB|CNY|million|thousand|days|times)\b",s,re.I)
               for s in intervening):
            continue
        candidates.append(dict(page=table.rows[0].page, years=years, year_boxes=labels,
                               printed_unit="%", unit_box=glyph, row_boxes=boxes,
                               observation_ids=[o.id for o in linked],
                               raw_columns=[dict(column=j, label=table.headers[j],
                                                 role=table.column_types[j], scale=table.column_scales[j])
                                            for j in range(1,len(table.headers))]))
    return candidates[0] if len(candidates)==1 else None
