"""Editable row-bound exhibits for the reviewed research layout."""
import re
from decimal import Decimal

from pptx.chart.data import CategoryChartData
from pptx.enum.chart import (XL_CHART_TYPE, XL_DATA_LABEL_POSITION, XL_LEGEND_POSITION,
                             XL_MARKER_STYLE, XL_TICK_LABEL_POSITION)
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from .fourier_brand import DEEP_PURPLE, TEXT, SURFACE, WHITE, MUTED
from .guided_typography import table_cell_size, table_matrix
from .presentation_style import FONT
from .pptx_export import _cell_style, _normalize_axis_ids, _rgb


def _horizontal(grid, width=6.85):
    """Fit the full data labels at 11pt or give each value a separate line."""
    from .text_capacity import _glyph_width
    series = grid["series"]
    usable = width * 72 - 86  # Chart frame minus value-axis labels and padding, in points.
    # Between clusters, the gap also separates labels. Within a cluster
    # adjacent labels are only one column width apart.
    pitch = 1 if len(series) == 1 else len(series) + .75
    slot = usable / (len(grid["periods"]) * pitch)
    widest = max(sum(_glyph_width(c, 11) for c in text) for row in series for text in row["raw"])
    return widest + 7 > slot


def plot_kind(grid, width=6.85, compact=False):
    """Only connect a complete series of comparable, consecutive annual observations."""
    if compact or _horizontal(grid, width):
        return "horizontal_bar"
    periods = [label.removesuffix("*") for label in grid["periods"]]
    if len(grid["series"]) == 1 and 3 <= len(periods) <= 5:
        values = grid["series"][0]["values"]
        if (all(re.fullmatch(r"[12]\d{3}财?年", p) for p in periods)
                and len({p[4:] for p in periods}) == 1
                and all(int(b[:4]) == int(a[:4])+1 for a, b in zip(periods, periods[1:]))
                and len(values) == len(periods)
                and (min(values) > 0 or max(values) < 0)):
            return "line"
    return "bar"


def planned_kind(item):
    from .guided_typography import displayed_exhibit_layout
    frame = displayed_exhibit_layout(item)
    return plot_kind(item["grid"], 6.85-frame.extra, frame.two_below)


NATIVE_KIND = {"line": XL_CHART_TYPE.LINE_MARKERS, "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
               "horizontal_bar": XL_CHART_TYPE.BAR_CLUSTERED}


def _value_scale(native, grid):
    """Keep signed values, a zero baseline and room outside both bar ends."""
    import math
    values = [v for row in grid["series"] for v in row["values"]]
    low, high = min(0, min(values)), max(0, max(values))
    if low == high:
        return
    span = high - low
    left = low - .24 * span if low < 0 else 0
    right = high + .24 * span if high > 0 else 0
    target = (right - left) / 6
    order = 10 ** math.floor(math.log10(target))
    step = next(m * order for m in (1, 2, 2.5, 5, 10) if m * order >= target)
    axis = native.value_axis
    axis.minimum_scale = math.floor(left / step) * step
    axis.maximum_scale = math.ceil(right / step) * step
    axis.major_unit = step


def _font(font, size, color=TEXT, bold=False):
    font.size = Pt(size)
    font.name = FONT
    font.bold = bold
    font.color.rgb = _rgb(color)


def add_values(data, name, values, number_format):
    """Keep the precise decimal tokens in both the native cache and the embedded XLSX.

    The spreadsheet writer serializes floats with 16 significant digits. For example
    9.3 can otherwise turn into 9.300000000000001 in the workbook alone.
    """
    numbers = [Decimal(str(v)) for v in values]
    # Keep integer cell tokens stable while the number format supplies any displayed zeros.
    data.add_series(name, [n.to_integral_value() if n == n.to_integral_value() else n for n in numbers],
                    number_format=number_format)


def table(slide, grid, *, below=False, bottom_shift=0., top_shift=0., label_width=0.):
    matrix = table_matrix(grid)
    count = len(matrix[0])
    # Round the measured inch offset before converting each row to integer EMUs.
    height = round(3.05 - bottom_shift, 2) if below else 3.54
    left = .25 if label_width else .42
    label_width = label_width or 1.94
    obj = slide.shapes.add_table(len(matrix), count, Inches(left), Inches((1.80 if below else 1.91) - top_shift),
                                 Inches(round(label_width + 4.89, 3)), Inches(height))
    obj.name = "table:source"
    content = obj.table
    content.columns[0].width = Inches(label_width)
    for col in list(content.columns)[1:]:
        col.width = Inches(4.89 / (count - 1))
    for i, row in enumerate(matrix):
        content.rows[i].height = Inches(height / len(matrix))
        for j, value in enumerate(row):
            cell = content.cell(i, j)
            cell.text = value
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            size = table_cell_size(count, value)
            _cell_style(cell, fill=DEEP_PURPLE if i == 0 else SURFACE if i % 2 else WHITE,
                        color=WHITE if i == 0 else TEXT, size=size, bold=not i or not j)
            cell.margin_left = cell.margin_right = Inches(.045)
            for p in cell.text_frame.paragraphs:
                p.font.name = FONT
                p.alignment = PP_ALIGN.RIGHT if j else PP_ALIGN.LEFT
                p.space_before = p.space_after = Pt(0)


def chart(slide, grid, colors, *, width=6.85, below=False, bottom_shift=0., top_shift=0., compact=False,
          left=.37, panel=None):
    values = CategoryChartData()
    values.categories = grid["periods"]
    # Keep native values in original source units, including accounting signs.
    digits = max(len(raw.rstrip("%)").partition(".")[2]) for row in grid["series"] for raw in row["raw"])
    fmt = "#,##0" + ("." + "#" * digits if digits else "")
    if grid["unit"] == "%":
        fmt += '"%"'
    fmt = fmt + ";(" + fmt + ");0"
    for row in grid["series"]:
        add_values(values, row["label"], row["values"], fmt)
    # A negative column in a shallow plot can drop its end label onto the
    # category axis. Give each signed amount its own horizontal bar.
    kind, name, bounds = panel or (plot_kind(grid, width, compact), "chart:source",
                                  (left, 2.17-top_shift, width, 2.68-bottom_shift if below else 3.45))
    obj = slide.shapes.add_chart(NATIVE_KIND[kind], *map(Inches, bounds), values)
    obj.name = name
    native = obj.chart
    _normalize_axis_ids(native)
    native.has_title = False
    native.has_legend = not panel
    if not panel:
        native.legend.position = XL_LEGEND_POSITION.BOTTOM
        native.legend.include_in_layout = False
        _font(native.legend.font, 12)
    native.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.LOW
    _font(native.category_axis.tick_labels.font, 11)
    native.value_axis.has_major_gridlines = False
    native.value_axis.tick_labels.number_format = "#,##0.##" if digits else "#,##0"
    _font(native.value_axis.tick_labels.font, 10, MUTED)
    plot = native.plots[0]
    if kind == "horizontal_bar":
        _value_scale(native, grid)
        plot.gap_width = 35
    elif kind == "bar":
        plot.gap_width = 75
        if panel:
            _value_scale(native, grid)
    plot.has_data_labels = True
    labels = plot.data_labels
    labels.show_value = True
    labels.number_format = fmt
    _font(labels.font, 11, DEEP_PURPLE, True)
    if kind == "line":
        amounts = grid["series"][0]["values"]
        positive = min(amounts) > 0
        _value_scale(native, grid)
        labels.position = XL_DATA_LABEL_POSITION.ABOVE if positive else XL_DATA_LABEL_POSITION.BELOW
    for series in native.series:
        color = colors[series.name]
        series.format.fill.solid()
        series.format.fill.fore_color.rgb = _rgb(color)
        if kind == "line":
            series.smooth = False
            series.format.line.color.rgb = _rgb(color)
            series.format.line.width = Pt(2.5)
            series.marker.style = XL_MARKER_STYLE.CIRCLE
            series.marker.size = 8
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = _rgb(color)
            series.marker.format.line.color.rgb = _rgb(color)
        else:
            series.invert_if_negative = False
            series.format.line.fill.background()
