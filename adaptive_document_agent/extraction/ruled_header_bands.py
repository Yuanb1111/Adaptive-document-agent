"""Reattach separated field tiers only with independent column geometry."""
from __future__ import annotations

import re

from .numeric_parser import parse_number
from .source_header_scope import _PERIOD_CELL, _UNIT_CELL


def _is_unit(word: str) -> bool:
    return bool(_UNIT_CELL.fullmatch(word.strip("()（）")))


def _aligned_dates(line, units, guides) -> bool:
    """Each date must have its own underline covering a disjoint set of units."""
    if len(line.words) < 2 or not all(_PERIOD_CELL.fullmatch(w.text) for w in line.words):
        return False
    positions = [(w.left + w.right) / 2 for w in units]
    assigned = []
    for word in line.words:
        matches = {(a, b) for a, y, b in guides if -1 <= y-line.bottom <= line.size + 3
                   and a-1 <= word.left and word.right <= b+1}
        if len(matches) != 1:
            return False
        left, right = matches.pop()
        covered = [i for i, x in enumerate(positions) if left-1 <= x <= right+1]
        if not covered:
            return False
        assigned.extend(covered)
    return assigned == list(range(len(units)))


def _strips(lines):
    """Intersect whitespace across the entire header and body, including wraps."""
    boxes = sorted((word.left, word.right) for line in lines for word in line.words)
    strips = []
    for left, right in boxes:
        if not strips or left - strips[-1][1] > 3.8:
            strips.append((left, right))
        else:
            strips[-1] = strips[-1][0], max(right, strips[-1][1])
    return strips


def _cells(line, strips):
    return [" ".join(w.text for w in line.words if start <= w.left and w.right <= end)
            for start, end in strips]


def _record_grid(tiers, body):
    """Read a field-per-column schedule with numeric and descriptive strips.

    Anchor numeric records to the printed unit tier. A 4-digit year, ID or
    duration inside another column does not establish a measure. All text
    stays in its original strip, including wrapped names and narrative cells.
    """
    strips = _strips([*tiers, *body])
    header = [_cells(line, strips) for line in [*tiers, body[0]]]
    if len(strips) < 3 or not all(header[-2]) or header[-1][0]:
        return None
    measures = [c for c, cell in enumerate(header[-1]) if cell]
    if len(measures) != len(body[0].words):
        return None
    if any(_PERIOD_CELL.fullmatch(cell) or parse_number(cell)
           for row in header[:-1] for cell in row if cell):
        return None
    rows = []
    count = 0
    for line in body[1:]:
        cells = _cells(line, strips)
        numeric = [c for c in measures if parse_number(cells[c])]
        if numeric or any(cells[c] in {"—", "–", "-", "Nil", "N/A"} for c in measures):
            rows.append(cells)
            count += len(numeric) >= 2
        elif not rows or (cells[0] and not any(cells[1:]) and
                          re.fullmatch(r"(?i)(?:for\s+)?(?:FY|\d{1,2}M|Q[1-4])\s*(?:19|20)\d{2}", cells[0])):
            rows.append(cells)
        else:
            # Never attach two independent records or a note to a value.
            if any(cells[c] and parse_number(rows[-1][c]) for c in measures):
                return None
            rows[-1] = [" ".join(filter(None, (old, new))) for old, new in zip(rows[-1], cells)]
    if count < 2:
        return None
    return header, rows, []


def recover_band(region, lines, rules, guides):
    """Use only the immediately preceding, matching full-width ruled band."""
    left, top, right, bottom, body = region
    if not body or len(body[0].words) < 2 or not all(_is_unit(w.text) for w in body[0].words):
        return region, None
    previous = [rule for rule in rules if rule[1] < top - 1]
    if not previous:
        return region, None
    a, start, b = previous[-1]
    if abs(a-left) > 2 or abs(b-right) > 2 or top-start > 120:
        return region, None
    tiers = [line for line in lines if start-.5 <= line.top and line.bottom <= top+.5]
    if (not tiers or len(tiers) > 10 or any(line.words[0].left < left-2 or
            line.words[-1].right > right+3 or re.search(r"[:：;。]$", line.text) for line in tiers)):
        return region, None
    if _aligned_dates(tiers[0], body[0].words, guides):
        if any(parse_number(w.text) for line in tiers[1:] for w in line.words):
            return region, None
        explicit_grid = None
    else:
        explicit_grid = _record_grid(tiers, body)
        if explicit_grid is None:
            return region, None
    return (left, start, right, bottom, [*tiers, *body]), explicit_grid


def scoped_caption(lines, top):
    """Retain a complete adjacent caption with an explicit scope qualifier."""
    before = [line for line in lines if 0 < top - line.bottom <= 88]
    if not before or top - before[-1].bottom > 30:
        return None
    block = [before[-1]]
    for line in reversed(before[:-1]):
        if block[0].top-line.bottom > max(10, line.size):
            break
        block.insert(0, line)
    text = "\n".join(line.text for line in block)
    caption = re.search(
        r"(?im)(?:^|[.!?]\s+)((?:the\s+)?(?:following\s+table|table\s+below|"
        r"following(?=\s+sets?\s+(?:out|forth)\s+(?:a\s+)?breakdown\s+of\b))\s+"
        r"(?:sets?\s+(?:out|forth)|shows?|presents?|provides?)\s+[^:;.!?]{5,270})[:：]$", text)
    if not caption:
        # A movement schedule may be introduced by a complete sentence
        # ending above the rule. Keep that sentence, not the entire paragraph.
        caption = re.search(
            r"(?im)(?:^|[.!?]\s+)((?:the\s+)?(?:following\s+tables?|tables?\s+below)\s+"
            r"(?:sets?\s+(?:out|forth)|shows?|presents?|provides?)\s+(?:the\s+)?"
            r"(?:movements?|changes?)\s+(?:of|in)\s+[^:;.!?]{2,240})[.:：]$", text)
    if not caption:
        return None
    return " ".join(caption[1].split()) + text[-1]
