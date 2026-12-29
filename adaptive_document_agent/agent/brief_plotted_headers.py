"""Recover printed column context for verified chart rows in partial source passages."""
import re
from collections import defaultdict


def _unique_span(text, tokens):
    """Locate the entire sequence, allowing only differences in whitespace."""
    if not tokens:
        return None
    pattern = r'(?<!\S)' + r'\s+'.join(map(re.escape, tokens)) + r'(?!\S)'
    matches = re.finditer(pattern, text)
    first = next(matches, None)
    return first if next(matches, None) is None else None


def _verified_periods(observations, page, table, row, header):
    periods = {}
    columns = table.column_periods
    if len(columns) != len(row.cells) or (row.column_periods and row.column_periods != columns):
        return periods
    for obs in observations:
        col = obs.column_id
        if (obs.validation_status != 'valid' or not obs.period or not obs.raw_value
                or obs.metric_original != row.cells[0] or col is None or not 0 < col < len(columns)
                or row.cells[col] != obs.raw_value or columns[col] != obs.period
                or columns.count(obs.period) != 1
                or not re.search(r'(?<!\d)' + re.escape(obs.period[-4:]) + r'(?!\d)', header)):
            continue
        if any(q.page == page and q.table_id == table.table_id and q.text == obs.raw_value
               for q in obs.evidence):
            periods.setdefault(obs.period, []).append(obs.id)
    return {period: ids[0] for period, ids in periods.items() if len(ids) == 1}


def _checked_rows(result, plotted, selected):
    """Yield only a printed row in the supplied quotations with a checked plotted cell."""
    if not plotted or not selected:
        return
    groups = defaultdict(list)
    for obs in result.observations:
        if obs.table_id and getattr(obs, 'row_id', None) is not None:
            groups[obs.table_id, obs.row_id].append(obs)
    if not groups:
        return
    tables = defaultdict(list)
    for page in result.document.pages:
        for table in page.tables:
            tables[table.table_id].append((page, table))
    for (table_id, index), observations in groups.items():
        if len(tables[table_id]) != 1 or not any(o.id in plotted for o in observations):
            continue
        (page, table), = tables[table_id]
        number = page.page_number
        if (number not in selected or table.page != number or table.source_layout_status != 'checked'
                or not table.raw_header_lines or table.raw_cells_include_headers is not False
                or not 0 <= index < min(len(table.rows), len(table.raw_cells))):
            continue
        row = table.rows[index]
        if (row.page != number or row.alignment_status != 'resolved' or not row.cells
                or row.cells != table.raw_cells[index] or not row.cells[0]):
            continue
        body = _unique_span(page.text, ' '.join(cell or '' for cell in row.cells).split())
        header = _unique_span(page.text, ' '.join(table.raw_header_lines).split())
        if (not body or not header or header.end() > body.start() or not 8 <= len(header[0]) <= 1600
                or not any(body[0] in quote and quote in page.text for quote in selected[number])):
            continue
        periods = _verified_periods(observations, number, table, row, header[0])
        if plotted.intersection(periods.values()):
            yield page, header[0], periods


def _passages(blocks, keys):
    passages = defaultdict(list)
    for key in keys:
        block = blocks[key]
        passages[block['page']].append(block['text'])
    return passages


def supply_plotted_headers(excerpts, blocks, result):
    """Append the raw page slice without displacing another passage or renumbering its ID."""
    charts = {key for slide in result.presentation_plan.slides if slide.slide_type == 'analysis'
              for key in slide.chart_ids}
    plotted = {key for chart in result.charts if chart.id in charts for key in chart.observation_ids}
    supplied = _passages(blocks, blocks)
    for source, header, _ in _checked_rows(result, plotted, supplied):
        page = source.page_number
        if any(header in text for text in supplied[page]):
            continue
        if header not in excerpts[page]:
            excerpts[page] += '\n[SEPARATE SOURCE PASSAGE]\n' + header
        blocks[f'p{page}_b{len(blocks) + 1}'] = dict(page=page, text=header)
        supplied[page].append(header)


def shared_row_header(result, plotted, periods, blocks, refs):
    """An unplotted interval needs its own checked cell in the very same cited row."""
    matches = []
    for page, header, cells in _checked_rows(result, plotted, _passages(blocks, refs)):
        if periods <= cells.keys() and any(cells[p] in plotted for p in periods):
            matches.extend(key for key, block in blocks.items()
                           if block['page'] == page.page_number and header in block['text']
                           and block['text'] in page.text)
    return matches[0] if len(matches) == 1 else None
