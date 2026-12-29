"""Expose a printed assurance marker and its physical year-column positions to readers."""
import re

from .positioned_headers import _lines


_LABEL = re.compile(r"\(?\s*(unaudited|audited)\s*\)?", re.I)


def _x(line):
    return (line[1] + line[2]) / 2


def column_alignment(page, table, header):
    """Corroborate existing statuses only. Do not derive new dates or audit conclusions."""
    ids = [i for i, period in enumerate(table.column_periods) if period]
    statuses = table.column_audit_statuses
    if (not header or len(ids) < 2 or not statuses or max(ids) >= len(statuses)
            or not any(statuses[i] in ("audited", "unaudited") for i in ids)):
        return
    periods = [table.column_periods[i] for i in ids]
    if not all(header.dates.get(p) for p in periods):
        return
    years = [header.dates[p][:4] for p in periods]
    if not re.search(r"(?<!\d)" + r"\s+".join(years) + r"(?!\d)", page.text[header.start:header.end]):
        return
    tiers = _lines(page)
    candidates = []
    for pos, line in enumerate(tiers):
        labels = [cell for cell in line if not re.fullmatch(r"notes?", cell[4], re.I)]
        if [item[4] for item in labels] == years:
            candidates.append((pos, labels))
    if len(candidates) != 1:
        return
    pos, line = candidates[0]
    centers = [_x(item) for item in line]
    gap = min(right - left for left, right in zip(centers, centers[1:]))
    if gap <= 0:
        return
    markers = []
    original = {t.strip().casefold() for t in table.raw_header_lines or []}
    for tier in tiers[pos + 1:pos + 5]:
        if tier[0][0] - line[0][3] > 48:
            break
        for item in tier:
            label = _LABEL.fullmatch(item[4])
            if not label or item[4].casefold() not in original:
                continue
            center = _x(item)
            near = [i for i, c in enumerate(centers) if abs(c - center) < .4 * gap]
            if (len(near) != 1 or item[2] - item[1] >= gap
                    or label[1].lower() != statuses[ids[near[0]]]):
                return
            markers.append(dict(text=item[4], center_x_pt=round(center, 2),
                                period=periods[near[0]], top_y_pt=round(item[0], 2)))
    marked = [p for p, i in zip(periods, ids) if statuses[i] != "unknown"]
    if not markers or [x["period"] for x in markers] != marked:
        return
    return dict(period_center_x_pt={p: round(x, 2) for p, x in zip(periods, centers)},
                year_top_y_pt=round(line[0][0], 2), printed_markers=markers)
