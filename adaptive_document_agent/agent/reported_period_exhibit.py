"""Display individually sourced annual and interim durations on separate bars."""
from adaptive_document_agent.utils.ids import stable_id

from .chart_series_context import interim_comparison


def reported_period_exhibit(result, chart, companion_ids, source_rows):
    """Extend only a selected duration exhibit with its bound same-row companion cells."""
    if (not companion_ids or chart.chart_type not in {'line', 'bar'}
            or chart.total_observation_ids or chart.x_dimension or chart.series_dimension):
        return chart
    primary = set(chart.observation_ids)
    rows = [o for o in result.observations if o.id in primary]
    if not rows or len(rows) != len(primary) or any(o.unit != 'days' or o.currency for o in rows):
        return chart
    extra, _ = interim_comparison(result, primary, source_rows)
    if not extra or not set(extra) <= set(companion_ids):
        return chart
    ids = [*chart.observation_ids, *extra]
    all_rows = [o for o in result.observations if o.id in ids]
    if (any(not o.evidence or o.validation_status != 'valid' or o.anomaly_notes for o in all_rows)
            or len({o.period for o in all_rows}) != len(ids)):
        return chart
    # The annual finding and its calculation keep their original inputs. This
    # additional native exhibit has a distinct identity and no connecting line.
    return chart.model_copy(update=dict(
        id=stable_id('chart', 'reported_duration_by_window', *ids),
        chart_type='bar', available_chart_types=['bar', 'table'], observation_ids=ids,
        source_pages=sorted({e.page for o in all_rows for e in o.evidence}),
        question='What duration was reported for each annual or interim period?',
        x_axis_title='Reporting period', show_data_labels=True))


def needs_period_exhibit_refresh(result, selection, source_rows):
    """A saved annual-only chart cannot carry its old publication review forward."""
    charts = {c.id: c for c in result.charts}
    pages = {d.insight_id: d.page for d in selection.decisions if d.page and d.page.companion_ids}
    for slide in result.presentation_plan.slides:
        if slide.slide_type != 'analysis' or len(slide.insight_ids) != 1:
            continue
        page = pages.get(slide.insight_ids[0])
        if page and any(cid not in charts or
                        reported_period_exhibit(result, charts[cid], page.companion_ids, source_rows).id != cid
                        for cid in slide.chart_ids):
            return True
    return False
