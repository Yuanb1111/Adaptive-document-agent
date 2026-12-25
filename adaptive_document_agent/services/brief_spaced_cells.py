"""Use original PDF line positions to distinguish separate table cells from grouped digits."""
import re
from collections import defaultdict

from adaptive_document_agent.agent.audit_source_layout import audit_source_page


_SPACED_INTEGER = re.compile(r'(?<![\w.,(+-])\d{1,3}(?:[ \t]+\d{3})+(?![\w.,)%])')
_GROUPED = re.compile(r'(?<!\S)\d{1,3}(?:,\d{3})+(?!\S)')


def _grouped_cells(text, page):
    """Separate comma-grouped neighbours only on a complete checked source line.

    Otherwise a general thousands parser can join '1,234 567,890' into a
    single quantity. Never split the digits of a cell or assemble excerpts.
    """
    if not page or not _GROUPED.search(text):
        return text
    quoted = {" ".join(line.split()) for line in text.splitlines() if _GROUPED.search(line)}
    lines = defaultdict(set)
    for table in getattr(page, "tables", ()):
        if table.source_layout_status != "checked":
            continue
        matches = quoted.intersection(" ".join(line.split()) for line in table.raw_body_lines)
        if not matches:
            continue
        for row in table.rows:
            if row.alignment_status != "resolved":
                continue
            cells = [" ".join(str(v).split()) for v in row.cells if v and str(v).strip()]
            # A wrapped row label can begin on a previous physical line.
            # Both amounts must belong to this row, not another row of the table.
            record = " ".join(cells)
            for line in matches:
                if record == line or record.endswith(" " + line):
                    lines[line].update(zip(cells[1:], cells[2:]))
    if not lines:
        return text
    result = []
    for line in text.splitlines(keepends=True):
        pairs = lines.get(" ".join(line.split()))
        if pairs:
            words = list(_GROUPED.finditer(line))
            for left, right in reversed(list(zip(words, words[1:]))):
                if ((left[0], right[0]) in pairs and line[left.end():right.start()].isspace()):
                    line = line[:left.end()] + " | " + line[right.start():]
        result.append(line)
    return "".join(result)


def separated_cells(text, page, layouts):
    """Return a numeric-validation view. Keep the cited text and page unchanged."""
    text = _grouped_cells(text, page)
    if not page or not page.text_blocks or not _SPACED_INTEGER.search(text):
        return text
    if page.page_number not in layouts:
        rows = defaultdict(list)
        for label,left,right,top in audit_source_page(page, reading_orientation=True).get('layout_lines', []):
            rows[top].append((label,left,right))
        layouts[page.page_number] = [sorted(row, key=lambda v: v[1]) for row in rows.values() if len(row) >= 3]
    rows = layouts[page.page_number]

    def replace(match):
        words = match[0].split()
        pattern = r'(?<![\w.,(+-])' + r'[ \t]+'.join(words) + r'(?![\w.,)%])'
        if len(re.findall(pattern,page.text)) != 1:
            return match[0]
        positions = [row[i:i+len(words)] for row in rows for i,(label,_,_) in enumerate(row)
                     if label == words[0] and [c[0] for c in row[i:i+len(words)]] == words]
        if len(positions) != 1:
            return match[0]
        # A wide gap between independent text boxes is required at every split.
        # A single span, tight typesetting or conflicting readings keep the original syntax.
        cells, = positions
        glyph_width = max((right-left)/len(label) for label,left,right in cells)
        if glyph_width <= 0 or any(b[1]-a[2] <= 2*glyph_width for a,b in zip(cells,cells[1:])):
            return match[0]
        return ' | '.join(words)

    return _SPACED_INTEGER.sub(replace,text)
