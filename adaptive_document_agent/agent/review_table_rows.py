"""Offer the reviewer literal coordinates on complete, independently positioned grids."""
import calendar
from collections import defaultdict
from dataclasses import dataclass
import re

from adaptive_document_agent.models.table import ExtractedTable
from .review_source_notes import ReviewCell, ReviewSourceNote, _cell_literal


@dataclass(frozen=True)
class _Cell:
    address: str
    page: int
    caption: str
    label: str
    period: str
    raw: str
    literal: str
    assurance: str
    observation: str | None
    section: str

    @property
    def row(self):
        return self.address.rsplit('.', 1)[0]


def _clean(text):
    return ' '.join(text.split())


def _caption(table, lines):
    """The complete printed header and body must occur together, once, in order."""
    header = [_clean(line) for line in table.raw_header_lines]
    block = header + [_clean(line) for line in table.raw_body_lines]
    if not header or not table.raw_body_lines or not all(block):
        return None
    starts = [i for i,line in enumerate(lines) if line == block[0] and lines[i:i+len(block)] == block]
    if len(starts) != 1:
        return None
    start, = starts
    # Stop at the calendar, reference or unit tier. Never use the place of
    # a number in the page text to decide which header it belongs to.
    title = []
    for line in header:
        if re.search(r'(?i)\b(?:years?|months?|ended|as (?:of|at)|(?:19|20)\d\d|notes?)\b', line):
            break
        if any(word in (*calendar.month_name[1:], *calendar.month_abbr[1:]) for word in line.split()):
            break
        if line.startswith('(') and title:
            break
        title.append(line)
    if title:
        caption = ' '.join(title)
    elif start and lines[start-1].endswith((':', '：')):
        caption = lines[start-1]
    else:
        return None
    if 12 <= len(caption) <= 180 and ' '.join(lines).count(caption) == 1:
        return caption
    return None


def _row_label(table, index, body):
    row = table.rows[index]
    if (not row.cells or not row.cells[0] or len(row.cells[0]) > 160 or row.is_section_header
            or row.page != table.page or row.alignment_status != 'resolved'
            or table.raw_cells[index] != row.cells or table.raw_cells.count(row.cells) != 1):
        return None
    label = row.cells[0]
    full = _clean(' '.join(v for v in row.cells if v))
    # One line or an intact consecutive wrap, including note markers and signs.
    pattern = r'(?m)^' + re.escape(full).replace(r'\ ', r'\s+') + r'$'
    if len(re.findall(pattern,body)) != 1:
        return None
    return label


def _cells(page, observations):
    lines = [_clean(line) for line in page.text.splitlines() if line.strip()]
    for ordinal, table in enumerate(page.tables):
        if (not isinstance(table, ExtractedTable) or table.source_layout_status != 'checked'
                or table.page != page.page_number
                or not table.rows or len(table.raw_cells) != len(table.rows)
                or not (caption := _caption(table, lines))):
            continue
        periods = table.column_periods
        columns = [j for j,p in enumerate(periods) if p and j and j < len(table.column_types)
                   and table.column_types[j] == 'amount' and periods.count(p) == 1]
        years = [re.findall(r'(?:19|20)\d\d', periods[j]) for j in columns]
        if (not columns or any(len(y) != 1 for y in years) or not any(
                re.findall(r'(?:19|20)\d\d', line) == [y[0] for y in years] for line in table.raw_header_lines)):
            continue
        body = '\n'.join(_clean(line) for line in table.raw_body_lines)
        from adaptive_document_agent.extraction.comparison_context import section_boundaries
        stops = section_boundaries(table)
        section = ''
        for i,row in enumerate(table.rows):
            if i in stops:
                section = ''
            if row.is_section_header:
                section = (row.cells[0] if row.cells and row.cells[0] and not any(row.cells[1:])
                           and row.cells == table.raw_cells[i] and row.cells[0] in body.splitlines() else '')
                continue
            if not (label := _row_label(table, i, body)):
                continue
            candidates = []
            for j in columns:
                if j >= min(len(row.cells), len(table.headers)) or not (raw := row.cells[j]):
                    continue
                matches = observations.get((table.table_id, i, j), [])
                if raw in {'–','—','-'} and not matches:
                    literal, oid = '“' + raw + '” (as printed)', None
                elif len(matches) == 1:
                    o, = matches
                    if (o.raw_value != raw or o.period != periods[j] or o.unit != 'currency'
                            or o.validation_status != 'valid' or not (literal := _cell_literal(o, table, j))
                            or not any(e.page == table.page and e.table_id == table.table_id
                                and e.row_label == label and e.column_label == table.headers[j]
                                and e.text == raw for e in o.evidence)):
                        continue
                    oid = o.id
                else:
                    continue
                status = table.column_audit_statuses[j] if j < len(table.column_audit_statuses) else 'unknown'
                candidates.append(_Cell(f'{table.page}.{ordinal}.{i}.{j}',table.page,caption,label,periods[j],
                                        raw,literal,status,oid,section))
            if any(c.observation for c in candidates):
                yield from candidates


def _catalog(result, pages):
    coordinates = defaultdict(list)
    for o in result.observations:
        coordinates[o.table_id, o.row_id, o.column_id].append(o)
    cells = [c for p in result.document.pages if p.page_number in pages for c in _cells(p, coordinates)]
    # Notes are stored as literal coordinates. Do not offer a duplicate that
    # would require resolving two identical row labels by the desired amount.
    by_location = defaultdict(list)
    for c in cells:
        by_location[c.page, c.caption, c.label, c.period].append(c)
    return {c.address: c for v in by_location.values() if len(v) == 1 for c in v}


def table_note_choices(result, pages):
    """A transport hint only. Publication independently rebuilds these coordinates."""
    rows = {}
    for cell in _catalog(result, pages).values():
        row = rows.setdefault(cell.row, dict(page=cell.page, caption=cell.caption, section=cell.section,
                                             row=cell.label, cells={}))
        row['cells'][cell.address] = [cell.period, cell.raw, cell.assurance]
    return list(rows.values())


def requested_table_notes(result, refs, pages):
    if not refs or len(refs) != len(set(refs)):
        return []
    catalog = _catalog(result, pages)
    if any(key not in catalog for key in refs):
        return []
    rows = defaultdict(list)
    for key in refs:
        cell = catalog[key]
        rows[cell.row].append(cell)
    notes = []
    for cells in rows.values():
        if not any(c.observation for c in cells) or len(cells) > 4:
            return []
        notes.append(ReviewSourceNote(page=cells[0].page, sentence=cells[0].caption, cells=[
            ReviewCell(row_label=c.label, period=c.period, raw_value=c.raw) for c in cells]))
    return notes


def render_table_note(note, result):
    """Bind exact source cells, keeping a printed dash separate from numeric evidence."""
    catalog = _catalog(result, {note.page})
    found = defaultdict(list)
    for cell in note.cells:
        matches = [c for c in catalog.values() if c.caption == _clean(note.sentence)
                   and (c.label, c.period, c.raw) == (cell.row_label, cell.period, cell.raw_value)]
        if len(matches) != 1:
            return None
        c, = matches
        if c in found[c.row]:
            raise ValueError('Duplicate table note cell.')
        found[c.row].append(c)
    facts, ids = [], set()
    for cells in found.values():
        if not any(c.observation for c in cells):
            raise ValueError('A printed dash needs a checked number in the same original row.')
        label = cells[0].label
        if cells[0].section:
            label = re.sub(r'^[–—•-]\s+', '', label)
            label = cells[0].section.rstrip(':：') + ' — ' + label
        parts = []
        for c in cells:
            if c.observation:
                ids.add(c.observation)
            period = c.period + (', unaudited' if c.assurance == 'unaudited' else '')
            parts.append(f'{period} — {c.literal}')
        facts.append(f'{label} ({" / ".join(parts)}).')
    return ' '.join([f'The source states, “{_clean(note.sentence)}”', *facts]), ids
