"""Separate printed data grids and interval legends under independent chart captions.

Use positioned text only. Neither bar heights nor differences in the values
establish a series, a column assignment or a new scope.
"""

import re

from adaptive_document_agent.models.table import ExtractedTable
from adaptive_document_agent.utils.ids import stable_id
from .source_geometry import rotate_box

_YEAR = re.compile(r"(?:19|20)\d{2}E?", re.I)
_INTERVAL = re.compile(rf"({_YEAR.pattern})[-–—]({_YEAR.pattern})", re.I)
_PERCENT = re.compile(r"[+-]?\d+(?:\.\d+)?[%％]")
_MISSING = {"-", "–", "—", "N/A"}


def _center(word):
    return (word.left + word.right) / 2


def _caption(lines, start, axis, periods):
    """A centered caption must name the exact endpoints on this axis."""
    for i in range(axis - 1, start - 1, -1):
        line = lines[i]
        if line.size < lines[axis].size * 1.15:
            continue
        match = _INTERVAL.search(line.text)
        if not match or match.end() != len(line.text) or match.groups() != (periods[0], periods[-1]):
            return None
        title = line.text
        if not match.start() and i > start:
            above = lines[i-1]
            if (0 <= line.top - above.bottom <= line.size and abs(above.size - line.size) < 1
                    and abs(above.words[0].left + above.words[-1].right
                            - line.words[0].left - line.words[-1].right) < line.size * 2):
                title = above.text + " " + title
                i -= 1
        subject = _INTERVAL.sub("", title).strip(" ,，:-")
        if subject and any(c.isalpha() for c in subject) and not re.search(r"[.!?。]$|[%％]", subject):
            return i, title, subject
        return None
    return None


def _annual_rows(lines, axis, rules):
    years = lines[axis].words
    gap = min(_center(b) - _center(a) for a, b in zip(years, years[1:]))
    if gap <= 0:
        return []
    rows = []
    for line in lines[axis+1:]:
        previous = lines[axis + len(rows)]
        if not any(previous.bottom - 1 <= y <= line.top + 1
                   and a <= years[0].left and b >= years[-1].right for a, y, b in rules):
            break
        label, values = line.words[:-len(years)], line.words[-len(years):]
        if (not label or not any(_PERCENT.fullmatch(w.text) for w in values)
                or label[-1].right >= values[0].left
                or any(w.text not in _MISSING and not _PERCENT.fullmatch(w.text) for w in values)
                or any(abs(_center(w) - _center(y)) > gap * .25 for w, y in zip(values, years))):
            break
        rows.append([" ".join(w.text for w in label), *(w.text for w in values)])
    return rows


def _legend(lines, periods):
    headers = [line for line in lines if line.words[0].text.casefold() == "cagr"]
    if len(headers) != 1:
        return None
    head, = headers
    intervals = [w for w in head.words[1:] if _INTERVAL.fullmatch(w.text)]
    if len(intervals) < 2 or len({w.text for w in intervals}) != len(intervals):
        return None
    for word in intervals:
        a, b = _INTERVAL.fullmatch(word.text).groups()
        if a not in periods or b not in periods or periods.index(a) >= periods.index(b):
            return None
    rows = []
    bottom = head.bottom
    left = head.words[0].left
    for line in lines:
        if line.top <= head.bottom or not any(_PERCENT.fullmatch(w.text) for w in line.words):
            continue
        # A separate plot label can share the baseline of a legend row.
        label = [w for w in line.words if w.right < intervals[0].left]
        values = [w for w in line.words if _PERCENT.fullmatch(w.text)]
        if (not label or not any(c.isalpha() for w in label for c in w.text)
                or len(values) != len(intervals)
                or any(not h.left <= _center(v) <= h.right for h, v in zip(intervals, values))):
            return None
        left = min(left, label[0].left)
        bottom = line.bottom
        rows.append([" ".join(w.text for w in label), *(w.text for w in values)])
    if not rows:
        return None
    return [head.words[0].text, *(w.text for w in intervals)], rows, (left, head.top, intervals[-1].right, bottom)


def chart_grids(region, lines, rules, page_number, width, height, rotation):
    """Split only complete panels. Preserve the original grid on uncertain geometry."""
    content = region[-1]
    axes = [line for line in content if len(line.words) >= 3
            and all(_YEAR.fullmatch(w.text) for w in line.words)]
    if len(axes) < 2 or content[0] is not axes[0]:
        return []
    tables = []
    start = 0
    for line in axes:
        axis = lines.index(line)
        periods = [w.text for w in line.words]
        rows = _annual_rows(lines, axis, rules)
        caption = _caption(lines, start, axis, periods)
        if not caption or len(rows) < 2 or len(periods) != len(set(periods)):
            return []
        position, title, subject = caption
        legend = _legend(lines[position+1:axis], periods)
        if not legend or (start and any(l in content for l in lines[start:position])):
            return []
        start = axis + 1 + len(rows)
        body = lines[axis:start]
        box = (min(l.words[0].left for l in body), line.top,
               max(l.words[-1].right for l in body), body[-1].bottom)
        for header, cells, bounds in (legend, (["", *periods], rows, box)):
            tables.append(ExtractedTable(
                table_id=stable_id("ruled_source", page_number, bounds), page=page_number,
                table_title=title, context_label=subject, raw_context_lines=[title],
                raw_header_cells=[header], raw_header_lines=[" ".join(header).strip()],
                raw_cells=cells, raw_body_lines=[" ".join(row) for row in cells],
                reading_bbox=bounds, bbox=rotate_box(bounds, width, height, (-rotation) % 360),
                source_rotation=rotation, source_layout_status="checked", confidence=.9))
    if any(l in content and not re.fullmatch(r"[–—-]\s*\d+\s*[–—-]", l.text) for l in lines[start:]):
        return []
    return tables
