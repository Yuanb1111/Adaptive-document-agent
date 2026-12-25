"""Keep period labels and amounts legible on narrow, editable bar panels."""
from pptx.enum.chart import XL_CHART_TYPE, XL_TICK_LABEL_POSITION
from pptx.util import Pt

from .text_capacity import wrap_copy


def use_horizontal(measure, series, width):
    """Choose the orientation before serialization, using the actual label widths."""
    if measure.mark != "bar" or len(series.periods) < 3:
        return False
    # A vertical chart also needs its value axis and outside plot margins.
    pitch = (width - .90) / len(series.periods)
    return any(len(wrap_copy(period, pitch, 10)) > 1 or
               len(wrap_copy(str(o.raw_value), pitch, 12)) > 1
               for period,o in zip(series.periods,series.observations,strict=True))


def style_horizontal(chart, rect):
    """Keep the chronology top to bottom and leave room for the outside labels."""
    axis = chart.category_axis
    axis.reverse_order = True
    axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    axis.tick_labels.font.size = Pt(10)
    chart.value_axis.tick_label_position = XL_TICK_LABEL_POSITION.NONE
    chart.value_axis.format.line.fill.background()
    plot = chart.plots[0]
    plot.gap_width = 75
    plot.has_data_labels = True
    labels = plot.data_labels
    labels.font.size = Pt(11)
    # Preserve a common zero baseline when panels were aligned. The space is
    # for the widest signed label, not an adjustment to the workbook data.
    value_axis = chart.value_axis
    points = [v for v in chart.series[0].values if v is not None]
    if not points:
        raise ValueError("A labelled bar panel needs at least one observed amount.")
    if min(points) >= 0:
        value_axis.minimum_scale = 0
        value_axis.maximum_scale = max(value_axis.maximum_scale or 0, max(points)*1.65, 1e-12)
    elif max(points) <= 0:
        value_axis.maximum_scale = 0
        value_axis.minimum_scale = min(value_axis.minimum_scale or 0, min(points)*1.65)


def verify_orientation(chart, measure, series, width, height):
    """Reject a crowded or incomplete chart after reopening its native file."""
    if not use_horizontal(measure,series,width):
        return
    plot = chart.plots[0]
    if (chart.chart_type != XL_CHART_TYPE.BAR_CLUSTERED
            or not plot.has_data_labels or not chart.category_axis.reverse_order
            or chart.category_axis.tick_label_position != XL_TICK_LABEL_POSITION.LOW
            or height / len(series.periods) < .235):
        raise ValueError("Crowded or missing native period and amount labels.")
