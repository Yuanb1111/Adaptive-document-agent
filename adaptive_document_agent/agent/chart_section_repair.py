"""Repair display labels without rewriting a checkpoint's extraction or evidence."""
import re

from adaptive_document_agent.document_model import display_metric_name
from adaptive_document_agent.services.presentation_labels import scope_dimensions
from .chart_planner import ChartPlanner


def _wrapped_fragment(table, section, target):
    """Require a broken three-line label followed by a subtotal before this row."""
    rows = table.rows
    if not (target is not None and 0 < target < len(rows) and rows[target - 1].is_subtotal):
        return False
    headers = [i for i, row in enumerate(rows[:target]) if row.is_section_header]
    if len(headers) < 2 or headers[-1] != headers[-2] + 1:
        return False
    i = headers[-1]
    if i + 1 >= target - 1:
        return False
    first, middle, last = [r.cells for r in rows[i - 1:i + 2]]
    if (not first or not middle or not last or any(first[1:]) or any(middle[1:])
            or not first[0] or first[0].endswith((':', '：')) or middle[0] != section
            or not re.search(r'(?:\band|\bor|&)$', section, re.I)
            or not last[0] or not last[0][0].islower() or not any(last[1:])):
        return False
    lines = table.raw_body_lines
    return any(a == first[0] and b == section and c.startswith(last[0] + ' ')
               for a, b, c in zip(lines, lines[1:], lines[2:]))


def repair_chart_section(result, slide, page, reason):
    """Use only the exact model-authored title and message bound by the caller."""
    if len(slide.chart_ids) != 1 or not page or not page.source_context:
        return False
    chart = next((c for c in result.charts if c.id == slide.chart_ids[0]), None)
    if (not chart or chart.bound_measure_heading or chart.analysis_task_id or chart.x_dimension
            or chart.series_dimension or chart.composition_table_id or chart.total_observation_ids
            or chart.chart_type not in {'bar', 'horizontal_bar', 'line', 'area'}
            or chart.x_axis_title != 'Period' or len(chart.source_pages) != 1
            or not set(chart.observation_ids) <= set(slide.observation_ids)):
        return False
    rows = [o for o in result.observations if o.id in chart.observation_ids]
    if len(rows) < 2 or len(rows) != len(chart.observation_ids):
        return False
    first = rows[0]
    old, metric, section = display_metric_name(first), first.metric_original, first.parent_section
    heading = page.title
    if (not section or old != f'{section}: {metric}' or old.casefold() not in reason.casefold()
            or chart.title != f'{old} — Reported Values' or chart.y_axis_title != ChartPlanner._metric_title(old, rows)
            or slide.title != heading or len(heading) > 180 or heading.casefold() not in page.message.casefold()
            or not heading.casefold().endswith(' ' + metric.casefold()) or heading == old):
        return False
    source, = chart.source_pages
    tables = [t for p in result.document.pages if p.page_number == source
              for t in p.tables if t.table_id == first.table_id and t.page == source]
    if len(tables) != 1 or not _wrapped_fragment(tables[0], section, first.row_id):
        return False
    cells = tables[0].rows[first.row_id].cells
    if not cells or cells[0] != metric:
        return False
    for row in rows:
        if (row.table_id != first.table_id or row.row_id != first.row_id or row.entity
                or row.category_dimensions or scope_dimensions(row) or not row.period
                or row.parent_section != section or row.dimensions.get('section') != section
                or row.metric_original != metric or display_metric_name(row) != old
                or not row.column_id or not 0 < row.column_id < len(cells)
                or row.value is None or cells[row.column_id] != row.raw_value
                or not any(e.page == source and e.table_id == row.table_id and e.row_label == metric
                           and e.text == row.raw_value for e in row.evidence)):
            return False
    repaired = chart.model_copy(update=dict(bound_measure_heading=heading,
        title=f'{heading} — Reported Values', y_axis_title=ChartPlanner._metric_title(heading, rows)))
    result.charts = [repaired if c is chart else c for c in result.charts]
    return True
