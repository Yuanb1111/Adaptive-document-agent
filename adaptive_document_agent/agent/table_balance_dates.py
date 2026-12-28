"""Recover as-of labels for a series drawn from separate, explicitly dated tables."""
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from .exhibit_subject import _primary_row


def table_dates(rows, pages):
    """A year alone is never a date. Bind each amount to its own spanning header."""
    if (len(rows) < 2 or len({r.period for r in rows}) != len(rows)
            or len({r.table_id for r in rows}) != len(rows)
            or any(not re.fullmatch(r'(?:19|20)\d{2}', r.period or '') or r.period_start
                   or r.audited_status not in (None, 'unknown') for r in rows)):
        return {}
    first = rows[0]
    dates = {}
    for row in rows:
        if any(getattr(first, key) != getattr(row, key) for key in (
                'metric_original', 'entity', 'category_dimensions', 'dimensions',
                'currency', 'unit', 'unit_scale', 'raw_unit', 'column_id')):
            return {}
        bound = _primary_row(row.metric_original, [row.id], {row.id: row}, pages)
        if not bound:
            return {}
        page, proof = bound
        table = next(t for t in page.tables if t.table_id == row.table_id)
        width = len(table.headers)
        if (not table.raw_header_lines or not table.raw_header_cells
                or any(t.table_id == row.table_id and any(getattr(t, key) != getattr(table, key)
                           for key in ('raw_header_lines', 'raw_header_cells', 'raw_header_spans'))
                       for t in page.raw_tables)
                or table.raw_header_spans != [(0, 1, width - 1)]
                or table.column_periods != [None] + [row.period] * (width - 1)
                or table.headers[row.column_id] != first.evidence[0].column_label):
            return {}
        heading = table.raw_header_lines[0]
        if (not re.fullmatch(r'As (?:of|at) [A-Za-z]+ \d{1,2}, \d{4}', heading, re.I)
                or table.raw_header_cells[0] != ['', heading] + [''] * (width - 2)):
            return {}
        days = literal_calendar_dates(heading)
        if len(days) != 1:
            return {}
        day, = days
        if day[:4] != row.period or any(d and d != day for d in (row.as_of_date, row.period_end)):
            return {}
        # A second dated section between this heading and the row breaks ownership.
        before = [' '.join(s.split()) for s in page.text[:proof.source.start].splitlines() if s.strip()]
        if before.count(heading) != 1:
            return {}
        lines = before[before.index(heading):]
        if (lines[:len(table.raw_header_lines)] != table.raw_header_lines
                or any(literal_calendar_dates(s) for s in lines[1:])):
            return {}
        dates[row.id] = day
    return dates if len(dates) == len(rows) else {}


def dated_rate(message, chart, rows, result):
    """Expand only the exact Python percentage-change caption, never authored copy."""
    from .chart_series_context import available_chart_rates
    from .closing_comparison import _date

    dates = table_dates(rows, result.document.pages)
    if not dates or dates != chart.bound_closing_dates:
        raise ValueError('The displayed balance dates no longer match their original cells')
    ordered = sorted(rows, key=lambda o: o.period)
    first, last = ordered[0], ordered[-1]
    interval = f'from {first.period} to {last.period}.'
    rates = available_chart_rates(result, set(dates))
    if not any(rate.startswith('The calculated ') and rate.endswith(interval)
               and (message == rate or message.endswith(' ' + rate)) for rate in rates.values()):
        raise ValueError('The dated comparison must reproduce the selected percentage change')
    return message[:-len(interval)] + f'from {_date(dates[first.id])} to {_date(dates[last.id])}.'


def bind_table_dates(result):
    """Upgrade the draft before measuring it and before independent source review."""
    from .chart_series_context import selected_rate
    from .closing_comparison import _series
    from .retained_analysis import selected_record
    from adaptive_document_agent.services.presentation_editorial import stamp_editorial_review

    record = selected_record(result) or {}
    if not record.get('chart_interpretation') or result.finalization is not None:
        return
    charts = {c.id: c for c in result.charts}
    insights = {i.id: i for i in result.insights}
    changed = False
    for slide in result.presentation_plan.slides:
        if (slide.slide_type != 'analysis' or len(slide.chart_ids) != 1 or len(slide.insight_ids) != 1
                or not slide.bullets or slide.bullets[0] != slide.message):
            continue
        iid, = slide.insight_ids
        chart = charts.get(slide.chart_ids[0])
        if (not chart or iid not in insights or chart.bound_closing_dates or chart.closing_change_id
                or chart.id != record.get('approved_chart_ids', {}).get(iid)
                or chart.x_dimension or chart.series_dimension or chart.total_observation_ids
                or chart.chart_type not in {'line', 'area', 'bar', 'horizontal_bar'}
                or set(slide.observation_ids) != set(chart.observation_ids)):
            continue
        rows = _series(chart, result.observations)
        dates = table_dates(rows, result.document.pages)
        if not dates or len(dates) != len(chart.observation_ids):
            continue
        rate = selected_rate(result, insights[iid], set(dates))
        if (not rate or rate[0] not in slide.calculation_ids or not rate[1].startswith('The calculated ')
                or not slide.message.endswith(rate[1])):
            continue
        chart.bound_closing_dates = dates
        message = dated_rate(slide.message, chart, rows, result)
        if slide.selection_reason == slide.message:
            slide.selection_reason = message
        for theme in result.presentation_plan.themes:
            if theme.id == slide.theme_id and theme.rationale == slide.message:
                theme.rationale = message
        slide.message = slide.bullets[0] = message
        changed = True
    if changed:
        result.presentation_plan = stamp_editorial_review(result.presentation_plan, result, origin='repaired')
