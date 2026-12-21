"""Prove a displayed constituent using a physical section, detail rows and the closing total."""
from adaptive_document_agent.services.claim_facts import Reference, Role, TableCell, TableComponent
from adaptive_document_agent.services.relation_spans import keys, original, words

from .change_evidence import _cut
from .operating_evidence import _literal


def _heading(row):
    return row.is_section_header or not any(cell and cell.strip() for cell in row.cells[1:])


def total_label(text):
    label = keys(text or "")
    return bool(label) and (label[0] in {"total", "subtotal"} or label[-1] == "total")


def _total(row):
    return row.is_subtotal or total_label(row.cells[0])


def _matches_heading(heading, total):
    title = keys(heading.cells[0] or "")
    label = keys(total.cells[0] or "")
    if not title or not label or not _total(total):
        return False
    return (label[0] in {"total", "subtotal"} and label[1:] == title or
            label[-1] == "total" and label[:-1] == title or
            total.is_subtotal and label == title or label in {("total",), ("subtotal",)})


def _physical_block(page, rows, index):
    """Exact token order on the original page. Never stitch rows from different tables."""
    rendered = [" ".join(c for c in row.cells if c and c.strip()) for row in rows]
    match = _literal(page.text, " ".join(rendered))
    if not match:
        return
    block = original(Reference(page.page_number, 0, len(page.text), page.text), match)
    tokens = words(block.text)
    sizes = [len(words(text)) for text in rendered]
    if not all(sizes) or len(tokens) != sum(sizes):
        return
    start = sum(sizes[:index])
    item = _cut(block, tokens[start].start, tokens[start + sizes[index] - 1].end)
    total = _cut(block, tokens[-sizes[-1]].start, tokens[-1].end)
    return block, item, total


def _display_cells(table, index, total, observations, ids):
    row = table.rows[index]
    cells = []
    for oid in ids:
        obs = observations.get(oid)
        if not obs or obs.table_id != table.table_id or obs.row_id != index:
            continue
        col = obs.column_id
        if (obs.id != oid or obs.value is None or obs.validation_status != "valid" or obs.anomaly_notes
                or col is None or not 0 < col < min(len(row.cells), len(table.column_periods))
                or row.cells[col] != obs.raw_value or table.column_periods[col] != obs.period
                or not any(e.page == table.page and e.table_id == table.table_id and e.row_label == row.cells[0]
                           for e in obs.evidence)):
            raise ValueError("Stale component cell or period")
        cells.append(TableCell(oid, col, obs.period, obs.raw_value, total.cells[col],
                               obs.value, obs.unit, obs.unit_scale, obs.currency))
    if not cells or len({c.column for c in cells}) != len(cells):
        return ()
    return tuple(sorted(cells, key=lambda cell: cell.column))


def _candidates(page, item, group, observations, ids):
    for table in page.tables:
        if table.page != page.page_number:
            continue
        header = None
        for stop, row in enumerate(table.rows):
            if _heading(row):
                header = stop
                continue
            if not _total(row):
                continue
            first, header = header, None
            if (first is None or keys(row.cells[0]) != keys(group)
                    or not _matches_heading(table.rows[first], row)):
                continue
            block = table.rows[first:stop+1]
            if any(r.page != table.page or r.alignment_status != "resolved" or not r.cells[0]
                   or len(r.cells) != len(table.column_periods) for r in block):
                continue
            hits = [i for i in range(first+1, stop) if keys(table.rows[i].cells[0]) == keys(item)]
            if len(hits) != 1:
                continue
            index, = hits
            cells = _display_cells(table, index, row, observations, ids)
            if not cells:
                continue
            physical = _physical_block(page, block, index-first)
            if physical:
                yield TableComponent(table.table_id, item, group, first, index, stop, *physical, cells)


def _one(pages, number, item, group, observations, ids):
    matches = [candidate for p in pages if p.page_number == number
               for candidate in _candidates(p, item, group, observations, ids)]
    if len(matches) != 1:
        raise ValueError("Expected one displayed detail row inside the cited section and total")
    return matches[0]


def bind_component(pair, source, coordinates, observations, pages):
    if not observations or not pages:
        raise ValueError("Missing original table and displayed observations")
    page, start, end = source.spans[pair.item_passage]
    other, left, right = source.spans[pair.group_passage]
    if page != other:
        raise ValueError("A table component and total must share their original table")
    ids = {oid for group in coordinates.values() for f in group if f.role == Role.OBSERVATION for oid in f.rows}
    edge = _one(pages, page, pair.item, pair.group, observations, ids)
    if (not start <= edge.item.start < edge.item.end <= end or not left <= edge.total.start < edge.total.end <= right
            or source.pages[page][edge.block.start:edge.block.end] != edge.block.text):
        raise ValueError("The declared passages do not contain their physical rows")
    return edge


def validate_component(edge, pages, observations, ids):
    if _one(pages, edge.block.page, edge.item_name, edge.group_name, observations, ids) != edge:
        raise ValueError("Stale table component evidence")
