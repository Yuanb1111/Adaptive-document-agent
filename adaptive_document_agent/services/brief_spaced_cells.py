"""Use original PDF line positions to distinguish separate table cells from grouped digits."""
import re
from collections import defaultdict

from adaptive_document_agent.agent.audit_source_layout import audit_source_page


_SPACED_INTEGER = re.compile(r'(?<![\w.,(+-])\d{1,3}(?:[ \t]+\d{3})+(?![\w.,)%])')


def separated_cells(text, page, layouts):
    """Return a numeric-validation view. Keep the cited text and page unchanged."""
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
