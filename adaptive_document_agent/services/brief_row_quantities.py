"""Bind a quoted table row to its own wrapped, parenthesized currency and scale."""
import re
from math import isfinite

from adaptive_document_agent.extraction.normalizer import infer_unit_defaults
from adaptive_document_agent.extraction.numeric_parser import parse_number
from adaptive_document_agent.extraction.source_geometry import rotate_box
from .brief_column_quantities import _CELL, _SCALES
from .source_quotes import normalize_quote

_UNIT_START = re.compile(r'\((?:[A-Z]{3}|US\$|HK\$|S\$) in$', re.I)
_UNIT_END = re.compile(r'(?:thousand|million|billion|trillion)s?\)', re.I)


def _row_lines(block, rotation):
    lines = []
    for line in block.get('lines') or ():
        if not isinstance(line, dict):
            return []
        box, text = line.get('bbox'), line.get('text')
        if (not isinstance(text, str) or not isinstance(box, (list, tuple)) or len(box) != 4
                or any(type(v) not in (int, float) or not isfinite(v) for v in box)
                or box[0] >= box[2] or box[1] >= box[3]):
            return []
        # The parser's reading text omits PDF leader glyphs. The complete row
        # still has to match the original page and this item's quotation.
        text = text.replace('\x02', ' ').strip()
        if text:
            lines.append((text, rotate_box(box, 0, 0, rotation)))
    return lines


def quoted_row_quantities(page, quote, source):
    from .brief_table_evidence import canonical_quantity, _number
    quoted = normalize_quote(quote)
    if page.reading_rotation not in (0, 90, 180, 270) or not re.search(
            r'\([a-z$]{2,4} in (?:thousand|million|billion|trillion)s?\) ', quoted):
        return set()
    blocks = [_row_lines(block, page.reading_rotation) for block in page.text_blocks]
    starts = [(match[0], box) for lines in blocks for text, box in lines
              if (match := _UNIT_START.search(text))]
    original = ' ' + normalize_quote(page.text) + ' '
    excerpt = ' ' + normalize_quote(source) + ' '
    supported = set()
    for lines in blocks:
        if len(lines) < 3 or not _UNIT_END.fullmatch(lines[0][0]):
            continue
        end, label_box = lines[0]
        left, top, right, bottom = label_box
        owners = [unit for unit, box in starts if abs(box[0] - left) < 1
                  and -.5 <= top - box[3] <= box[3] - box[1]]
        if len(owners) != 1:
            continue
        cells = lines[1:]
        if any(box[0] < previous[2] or min(bottom, box[3]) - max(top, box[1]) <
               .65 * min(bottom - top, box[3] - box[1])
               for (_, previous), (_, box) in zip(lines, cells)):
            continue
        if any(not (_CELL.fullmatch(text) or re.fullmatch(r'N/A|nil|[—–-]|\d+\.\s+\d+', text, re.I))
               for text, _ in cells):
            continue
        unit = owners[0] + ' ' + end
        row = ' ' + normalize_quote(unit + ' ' + ' '.join(text for text, _ in cells)) + ' '
        if original.count(row) != 1 or row not in excerpt or row not in ' ' + quoted + ' ':
            continue
        defaults = infer_unit_defaults(unit)
        if defaults.currency and defaults.scale in _SCALES:
            for text, _ in cells:
                if _CELL.fullmatch(text) and (number := parse_number(text.replace('−', '-'))) is not None:
                    supported.add(canonical_quantity(defaults.currency, _number(number.value), _SCALES[defaults.scale]))
    return supported
