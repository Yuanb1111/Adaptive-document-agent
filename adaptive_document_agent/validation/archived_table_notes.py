"""Identify old ambiguous rows that reproduce entire numbered PDF annotations."""

import re

from adaptive_document_agent.extraction.table_footnotes import starts_numbered_notes


def _hanging_paragraph(block):
    """Require a separate marker and at least two lines at the same hanging indent."""
    lines = block.get('lines') or []
    if len(lines) < 3 or not re.fullmatch(r'\(\d+\)', str(lines[0].get('text', '')).strip()):
        return False
    boxes = [line.get('bbox') for line in lines]
    if any(not isinstance(box, (tuple, list)) or len(box) != 4 or
           not all(isinstance(v, (int, float)) for v in box) for box in boxes):
        return False
    marker, first, *rest = boxes
    return (abs(marker[1] - first[1]) <= 2 and first[0] > marker[2]
            and all(abs(box[0] - first[0]) <= 2 for box in rest)
            and all(later[1] >= earlier[3] - 1 for earlier, later in zip(boxes[1:], rest)))


def archived_annotation_rows(table, page, observations):
    """Prove a trailing run against literal source blocks before excluding it from data QA."""
    if not table.table_id.startswith('borderless_table_') or table.page != page.page_number:
        return set()
    lines = table.raw_body_lines
    headings = [i for i in range(1, len(lines)) if starts_numbered_notes(lines, i)]
    if len(headings) != 1:
        return set()
    start = headings[0]
    heading = lines[start]
    paragraphs = [lines[start + 1]]
    for line in lines[start + 2:]:
        if re.match(r'^\(\d+\)\s+', line):
            paragraphs.append(line)
        else:
            paragraphs[-1] += ' ' + line
    count = len(paragraphs)
    if count >= len(table.rows) or len(table.raw_cells) < count:
        return set()
    # A table with a similar note elsewhere on this page is insufficient.
    source = ' '.join(page.text.split())
    if source.count(' '.join(lines[start - 1:])) != 1:
        return set()
    blocks = [' '.join(str(block.get('text', '')).split()) for block in page.text_blocks]
    matches = [i for i, block in enumerate(blocks) if block == heading
               and blocks[i + 1:i + count + 1] == paragraphs]
    if len(matches) != 1:
        return set()
    offset = matches[0] + 1
    labels = set()
    for i, (row, raw, paragraph) in enumerate(zip(table.rows[-count:], table.raw_cells[-count:], paragraphs)):
        cells = [cell for cell in row.cells if cell]
        if (row.page != page.page_number or row.alignment_status != 'ambiguous' or row.cells != raw
                or len(cells) != 2 or not row.cells[0] or not paragraph.endswith('.')
                or not _hanging_paragraph(page.text_blocks[offset + i])):
            return set()
        expected = (heading.rstrip(':：') + ' ' if i == 0 else '') + paragraph[:-1]
        if ' '.join(cells) != expected:
            return set()
        labels.add(cells[0])
    for obs in observations:
        if obs.effective_table_id == table.table_id and obs.metric_original.strip() in labels:
            return set()
        if any(ev.table_id == table.table_id and (not ev.row_label or ev.row_label.strip() in labels)
               for ev in obs.evidence):
            return set()
    return set(range(len(table.rows) - count, len(table.rows)))
