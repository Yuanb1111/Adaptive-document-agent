"""Presentation choices for adjacent native charts, using only their existing data."""

from collections import defaultdict
import re

from .presentation_axes import style_value_range


def split_change_caption(caption, unit):
    """Separate a signed change from its interval; leave narrative captions intact."""
    interval, _, amount = caption.rpartition(': ')
    if ' to ' not in interval or not re.fullmatch(r'[+-][\d,]+(?:\.\d+)?(?: .+)?', amount):
        return None
    if unit and amount.endswith(' ' + unit):
        amount = amount.removesuffix(' ' + unit)
    amount = re.sub(r'(?<=\d)\.0+(?= |$)', '', amount)
    return interval, amount


def align_comparison_axes(panels):
    """A common zero-based scale for parallel, comparable, visibly similar magnitudes."""
    groups = defaultdict(list)
    for chart, items, scale, unit, rect in panels:
        if not items or len(chart.series) != 1 or not unit:
            continue
        contexts = {(o.unit, o.currency, o.entity, o.period_type, o.period_basis, o.audited_status)
                    for o in items}
        if len(contexts) != 1 or items[0].unit not in {'currency', 'days', 'percent', 'percentage'}:
            continue
        points = chart.series[0].values
        if any(v is None for v in points) or not points or min(points) < 0 < max(points):
            continue
        peak = max(abs(v) for v in points)
        if not peak:
            continue
        periods = tuple((c.label or '') for c in chart.plots[0].categories)
        key = (unit, scale, contexts.pop(), periods, min(points) < 0, round(rect[1], 3), round(rect[3], 3))
        groups[key].append((chart, peak, rect[3], points))
    for group in groups.values():
        peaks = [peak for _, peak, _, _ in group]
        if len(group) < 2 or min(peaks) < max(peaks) / 3:
            continue
        values = [v for _, _, _, points in group for v in points]
        for chart, _, height, _ in group:
            # Shared bounds must preserve the panel's unit-specific tick format.
            axis = chart.value_axis
            tick_format = axis.tick_labels.number_format
            style_value_range(axis, values, height=height)
            axis.tick_labels.number_format = tick_format
