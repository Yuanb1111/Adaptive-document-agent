"""Factor repeated PDF coordinates while keeping literal text beside its position."""
import json

from .record_encoding import AXES, TABLE


def _encode_lines(lines):
    if not isinstance(lines, list) or len(lines) < 8:
        return lines
    if any(not isinstance(row, list) or len(row) != 4 or not isinstance(row[0], str)
           or any(type(n) not in (float, int) for n in row[1:]) for row in lines):
        return lines
    # Preserve numeric JSON types as well as coordinate values.
    def axis(values):
        values = list(values)
        points = sorted(set(values))
        if len(points) != len({repr(n) for n in values}):
            return [], {}
        return points, {n: i for i, n in enumerate(points)}

    xs, x_index = axis(n for row in lines for n in row[1:3])
    ys, y_index = axis(row[3] for row in lines)
    if not xs or not ys:
        return lines
    rows = [[text, x_index[left], x_index[right], y_index[top]] for text, left, right, top in lines]
    packed = {AXES: dict(x=xs, y=ys, rows=rows)}
    size = lambda value: len(json.dumps(value, ensure_ascii=False, separators=(',', ':')))
    return packed if size(packed) + 100 < size(lines) else lines


def factor_page_coordinates(encoded_pages):
    """Apply to an already encoded wire copy. Report whether a lookup table was used."""
    changed = False

    def update(container, key):
        nonlocal changed
        lines = container[key]
        packed = _encode_lines(lines)
        if packed is not lines:
            container[key] = packed
            changed = True

    if isinstance(encoded_pages, list):
        for page in encoded_pages:
            if isinstance(page, dict) and 'layout_lines' in page:
                update(page, 'layout_lines')
    elif TABLE in encoded_pages:
        table = encoded_pages[TABLE]
        if 'layout_lines' in table.get('constants', {}):
            update(table['constants'], 'layout_lines')
        if 'layout_lines' in table['columns']:
            index = table['columns'].index('layout_lines')
            for row in table['rows']:
                update(row, index)
    return changed
