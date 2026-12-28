"""Recover complete printed headings from text bounded by horizontal rules."""

import re

from .source_period_groups import _snapshot

_YEAR = re.compile(r"(?:19|20)\d{2}")
_PART = r"(?:\d{1,2}\s+[A-Za-z]+|[A-Za-z]+\s+\d{1,2},?)"
_DATE = re.compile(rf"({_PART})\s+({_YEAR.pattern})")
_UNIT = re.compile(r"(?i)(?:[A-Z]{3}|[A-Z]{0,3}\$|[£¥€])['’]000")


def calendar_row(text):
    """One complete calendar date per column. No introductory prose or trailing cells."""
    dates = list(_DATE.finditer(text))
    if len(dates) < 2 or _DATE.sub("", text).strip():
        return None
    values = [_snapshot(m[1], m[2]) for m in dates]
    return values if all(values) else None


def _section(sources, index):
    """An isolated enumerated heading on this page, never a running header."""
    if not index or not sources[index-1].text.endswith((":", "：")):
        return None
    for i in range(index-1, max(0, index-30), -1):
        line = sources[i]
        if not re.match(r"^\([a-zA-Z]\)\s", line.text):
            continue
        if (re.fullmatch(r"\([a-zA-Z]\)\s+[A-Z][^.:;!?]{3,96}", line.text)
                and line.top is not None and line.bottom is not None
                and sources[i-1].bottom is not None and sources[i+1].top is not None
                and min(line.top-sources[i-1].bottom, sources[i+1].top-line.bottom) >= line.bottom-line.top):
            return line.text
        break
    return None


def dated_measure_units(sources, index, first, page, headers, periods):
    """Prove dated measure pairs before interpreting a separated currency and scale."""
    if (index is None or not (dates := calendar_row(sources[index].text))
            or len(headers) != len(dates)*2 or periods != [d for d in dates for _ in range(2)]):
        return None
    parents = _bands(page, sources[index])
    if len(parents) != len(dates) or not (cells := _cells(sources[index], parents)):
        return None
    if any(not _DATE.fullmatch(cell) for cell in cells):
        return None
    for end in range(index+1, first-1):
        fields = _bands(page, sources[end])
        if len(fields) != len(headers):
            continue
        if any(abs(a-fields[2*i][0]) > 2 or abs(b-fields[2*i+1][1]) > 2
               for i, (a, b) in enumerate(parents)):
            return None
        names = [_cells(line, fields) for line in sources[index+1:end+1]]
        if not all(names) or [" ".join(x for x in group if x) for group in zip(*names)] != headers:
            return None
        units = _cells(sources[end+1], fields)
        if not units or any(not re.fullmatch(r"(?i)USD|RMB|CNY|HKD|GBP|EUR|US\$|HK\$", value)
                            for value in units[::2]):
            return None
        if any(not re.fullmatch(r"['’]000", scale) or not label.casefold().startswith("number of ")
               for scale, label in zip(units[1::2], headers[1::2])):
            return None
        return dict(enumerate(units, 1)), _section(sources, index)
    return None


def _bands(page, line):
    if line.bottom is None:
        return []
    bounds = sorted({(e["x0"], e["x1"]) for e in getattr(page, "edges", ())
                     if e.get("orientation") == "h" and -1 <= e["top"] - line.bottom <= 5})
    if len(bounds) < 2 or any(a[1] >= b[0] for a, b in zip(bounds, bounds[1:])):
        return []
    return bounds


def _cells(line, bands):
    """Each physical word must fit inside one and only one strip."""
    cells = [[] for _ in bands]
    for start, end, x, y in line.spans:
        hits = [i for i, (a, b) in enumerate(bands) if a-1 <= x <= y <= b+1]
        if len(hits) != 1:
            return None
        cells[hits[0]].append(line.text[start:end])
    return [" ".join(cell) for cell in cells] if any(cells) else None


def _titles(sources, end, bands):
    """Join contiguous multi-line labels without filling in a missing group."""
    rows = []
    for i in range(end, max(-1, end-6), -1):
        line = sources[i]
        if (line.top is None or line.bottom is None or not line.spans
                or i < end and not -1 <= sources[i+1].top-line.bottom <= (line.bottom-line.top)*.8):
            break
        cells = _cells(line, bands)
        if not cells or any(re.search(r"\d|[%％]", cell) for cell in cells):
            break
        rows.insert(0, cells)
    if not rows or not all(rows[-1]):
        return None
    labels = [" ".join(part for part in column if part) for column in zip(*rows)]
    if not all(any(c.isalpha() for c in label) and len(label) <= 100 for label in labels):
        return None
    return labels, [s.text for s in sources[end+1-len(rows):end+1]]


def dated_column_groups(sources, index, width, page):
    """Intersect a printed group tier with its separately ruled calendar columns."""
    if index is None or index < 2 or width < 2:
        return None
    last, dates, years = sources[index-2:index+1]
    if not re.fullmatch(rf"{_YEAR.pattern}(?:\s+{_YEAR.pattern})+", years.text):
        return None
    columns = _bands(page, years)
    if (len(columns) != width or _cells(years, columns) != years.text.split()
            or dates.bottom is None or years.top is None or not -1 <= years.top-dates.bottom <= 10):
        return None
    days = _cells(dates, columns)
    if not days or not all(re.fullmatch(_PART, day) for day in days):
        return None
    periods = [_snapshot(day, year) for day, year in zip(days, years.text.split())]
    if not all(periods):
        return None
    groups = _bands(page, last)
    if not groups and len(set(periods)) == width:
        from .reporting_scope import literal_reporting_scope
        if literal_reporting_scope(last.text):
            # The intervening owner heading closes any preceding flow table.
            # Only the new aligned dates apply to these balance columns.
            return periods, {}, [last.text, dates.text, years.text]
    if (not groups or len(groups) > width or dates.top is None or not -1 <= dates.top-last.bottom <= 12):
        return None
    owners = []
    for left, right in columns:
        candidates = [i for i, (a, b) in enumerate(groups) if a-1 <= left and right <= b+1]
        if len(candidates) != 1:
            return None
        owners.append(candidates[0])
    if set(owners) != set(range(len(groups))):
        return None
    names = _titles(sources, index-2, groups)
    if not names:
        return None
    labels, original = names
    return periods, {i+1: labels[j] for i, j in enumerate(owners)}, [*original, dates.text, years.text]


def ruled_field_labels(sources, first, width, page, anchors):
    """Read a non-period field tier above repeated units, e.g. a movement schedule."""
    if not anchors or width < 2:
        return None
    for i in range(first-1, max(0, first-10), -1):
        units = sources[i]
        if len(units.spans) != width or not all(_UNIT.fullmatch(s) for s in units.text.split()):
            continue
        bands = _bands(page, sources[i-1])
        if (len(bands) != width or _cells(units, bands) != units.text.split()
                or any(abs(right-edge) > 4 for right, (_, edge) in zip(anchors[0], bands))):
            return None
        names = _titles(sources, i-1, bands)
        if names:
            return names[0], [*names[1], units.text]
    return None


def captioned_fields(sources, group, width, page):
    """Find a dated introduction or scenario and its complete ruled fields.

    Header text is assigned by physical containment. A group label can only
    qualify the child strips covered by its own rule, never the whole table.
    """
    first = group[0].line_index
    if first < 2 or width < 2:
        return None
    bands = _bands(page, sources[first-1])
    if (len(bands) != width+1 or any(len(row.boxes) != width or any(
            not (a-2 <= x <= y <= b+2) for (a, b), (x, y) in zip(bands[1:], row.boxes)) for row in group)):
        return None
    last = _cells(sources[first-1], bands)
    if not last or not all(last):
        return None
    caption = sources[first-2].text
    when = re.search(r"(?i)\b(?:as (?:of|at)|on)\s+(" + _DATE.pattern + r")\s*[:：]$", caption)
    if when and len(_DATE.findall(caption)) == 1 and (day := _snapshot(when[2], when[3])):
        return last[1:], {}, [caption, sources[first-1].text], day

    # A common caption introduces two or more parallel assumptions. The
    # ungrouped measures can start at the same height as those assumptions.
    start = next((i for i in range(first-3, max(-1, first-14), -1)
                  if re.match(r"(?i)^(?:based on|assuming|under)\s+", sources[i].text)
                  and re.search(r"\d", sources[i].text)), None)
    if start is None:
        return None
    parents = [(i, b) for i in range(start+1, first-1) if (b := _bands(page, sources[i]))]
    if len(parents) != 1:
        return None
    split, strips = parents[0]
    owners = {}
    for j, (a, b) in enumerate(strips):
        covered = [i for i, (x, y) in enumerate(bands) if a-1 <= x and y <= b+1]
        if (len(covered) < 2 or 0 in covered or abs(bands[covered[0]][0]-a) > 2
                or abs(bands[covered[-1]][1]-b) > 2):
            return None
        owners.update({i: j for i in covered})
    fields, groups = [[] for _ in bands], [[] for _ in strips]
    for i in range(start+1, first):
        line = sources[i]
        for a, b, left, right in line.spans:
            hits = [j for j, (x, y) in enumerate(strips) if x-1 <= left <= right <= y+1] if i <= split else []
            if len(hits) == 1:
                groups[hits[0]].append(line.text[a:b])
                continue
            hits = [j for j, (x, y) in enumerate(bands) if x-1 <= left <= right <= y+1]
            if len(hits) != 1 or i <= split and hits[0] in owners:
                return None
            fields[hits[0]].append(line.text[a:b])
    if not all(groups) or not all(fields):
        return None
    names = [" ".join(field) for field in fields[1:]]
    labels = {i: " ".join(groups[j]) for i, j in owners.items()}
    return names, labels, [s.text for s in sources[start:first]], None
