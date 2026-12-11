"""Validate a quoted amount in the last column of a positioned source grid."""
import re

from adaptive_document_agent.extraction.normalizer import infer_unit_defaults
from adaptive_document_agent.extraction.numeric_parser import parse_number
from .brief_column_quantities import _CELL, _HEADER, _SCALES, _contains_line
from .brief_row_quantities import _row_lines
from .source_quotes import normalize_quote


def quoted_last_column(page, quotes, source):
    """Require both printed rows, an adjacent first cell and an uninterrupted column."""
    from .brief_table_evidence import _number, canonical_quantity

    if page.reading_rotation not in (0, 90, 180, 270) or not any(
            re.search(r'\b(?:thousand|million|billion|trillion)s?\b', q) for q in quotes):
        return set()
    lines = sorted((line for block in page.text_blocks for line in _row_lines(block, page.reading_rotation)),
                   key=lambda line: (line[1][1], line[1][0]))
    headers = [(text, box) for text, box in lines if _HEADER.fullmatch(text)]
    if len(headers) != 1:
        return set()
    header, box = headers[0]
    unit = infer_unit_defaults(header)
    if not unit.currency or unit.scale not in _SCALES:
        return set()
    source_rows = [normalize_quote(line) for line in page.text.splitlines() if line.strip()]
    excerpt = normalize_quote(source)

    def cited_row(cells, *, complete=False):
        suffix = normalize_quote(' '.join(text for text, _ in cells[-2:]))
        matches = [row for row in source_rows if (' ' + row).endswith(' ' + suffix)]
        if len(matches) != 1:
            return False
        proof = matches[0] if complete else suffix
        return (_contains_line(excerpt, proof) and any(_contains_line(q, proof) for q in quotes)
                and sum(_contains_line(row, proof) for row in source_rows) == 1)

    height = box[3] - box[1]
    rows = []
    for text, cell in lines:
        if cell[1] < box[1] - height * .4:
            continue
        if cell[3] - cell[1] > 2 * height and (cell[2] <= box[0] or cell[0] >= box[2]):
            continue
        if not rows or cell[1] - rows[-1][0][1][1] > height * .4:
            rows.append([])
        rows[-1].append((text, cell))
    if not rows:
        return set()
    header_row = sorted(rows[0], key=lambda line: line[1][0])
    if len(header_row) < 2 or header_row[-1] != (header, box) or not cited_row(header_row, complete=True):
        return set()
    previous_bottom, first_cell = box[3], None
    supported = set()
    for row in rows[1:]:
        row.sort(key=lambda line: line[1][0])
        raw, cell = row[-1]
        if min(b[1] for _, b in row) - previous_bottom > 2.5 * height:
            break
        previous_bottom = max(b[3] for _, b in row)
        if cell[2] <= box[0]:
            continue
        if (len(row) < 2 or not _CELL.fullmatch(raw) or cell[0] < box[0] - .5
                or cell[2] > box[2] + .5 or row[-2][1][2] >= box[0]):
            break
        if first_cell is None:
            if cell[1] - box[3] > 2 * height:
                break
            first_cell = cell
        elif min(abs(cell[2] - first_cell[2]),
                 abs(cell[0] + cell[2] - first_cell[0] - first_cell[2]) / 2) > 1:
            break
        if cited_row(row) and (number := parse_number(raw.replace('−', '-'))) is not None:
            supported.add(canonical_quantity(unit.currency, _number(number.value), _SCALES[unit.scale]))
    return supported
