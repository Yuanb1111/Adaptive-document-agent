"""Editable PowerPoint category plots and validation of both the cache and the workbook."""
from __future__ import annotations

from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_DATA_LABEL_POSITION, XL_TICK_LABEL_POSITION, XL_TICK_MARK
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

from adaptive_document_agent.agent.guided.figure_sources import number
from .fourier_brand import CHART_COLORS, DEEP_PURPLE, PRIMARY, SURFACE, TECH_BLUE
from .guided_exhibits import _font, add_values
from .guided_workbook import verify_workbook
from .pptx_export import _normalize_axis_ids, _rgb


def category_grid(figure: dict) -> dict:
    ring = figure["kind"] == "breakdown"
    rows = figure["rows"] if ring else list(reversed(figure["rows"]))
    raw = [row[1 if ring else 2] for row in rows]
    percent = ring or figure["kind"] == "growth"
    values = [float(number(v)/100 if percent else number(v)) for v in raw]
    name = figure["series_name"]
    return dict(periods=[r[0] for r in rows], series=[dict(label=name, values=values, raw=raw)])


def _element(root, key, value):
    child = root.find(qn("c:"+key))
    if child is None:
        child = OxmlElement("c:"+key)
        root.append(child)
    child.set("val", str(value))


def _align_plot(chart):
    """Fix the inner plot, not the outer padded box, to the aligned numeric rows."""
    area = chart._chartSpace.xpath("./c:chart/c:plotArea")[0]
    for existing in area.xpath("./c:layout"):
        area.remove(existing)
    layout = OxmlElement("c:layout")
    area.insert(0, layout)
    manual = OxmlElement("c:manualLayout")
    layout.append(manual)
    for key, val in (("layoutTarget", "inner"), ("xMode", "edge"), ("yMode", "edge"),
                     ("wMode", "factor"), ("hMode", "factor"), ("x", .015), ("y", 0), ("w", .955), ("h", 1)):
        _element(manual, key, val)


def _paint(point, color):
    point.format.fill.solid()
    point.format.fill.fore_color.rgb = _rgb(color)
    point.format.line.fill.background()


def add_category_chart(slide, figure: dict, bounds: tuple[float, ...], *, companion=False) -> None:
    grid = category_grid(figure)
    ring = figure["kind"] == "breakdown"
    source = grid["series"][0]
    data = CategoryChartData()
    data.categories = grid["periods"]
    digits = max(len(v.rstrip("%").partition(".")[2]) for v in source["raw"])
    percent = ring or figure["kind"] == "growth"
    fmt = ("0" if percent else "#,##0") + ("."+"0"*digits if digits else "") + ("%" if percent else "")
    add_values(data, source["label"], source["values"], fmt)
    kind = XL_CHART_TYPE.DOUGHNUT if ring else XL_CHART_TYPE.BAR_CLUSTERED
    shape = slide.shapes.add_chart(kind, *map(Inches, bounds), data)
    shape.name = "chart:source-companion" if companion else "chart:source-category"
    alt = "，".join(" ".join(row) for row in figure["rows"])
    shape.element.xpath("./p:nvGraphicFramePr/p:cNvPr")[0].set("descr", f"{source['label']}。{alt}")
    chart = shape.chart
    chart.has_title = chart.has_legend = False
    _font(chart.font, 12, DEEP_PURPLE)
    plot = chart.plots[0]
    plot.vary_by_categories = ring
    series = chart.series[0]
    if ring:
        _paint(series, PRIMARY)
        _element(plot._element, "firstSliceAng", 0)
        _element(plot._element, "holeSize", 67)
        for i in range(len(grid["periods"])):
            pt = series.points[i]
            _paint(pt, CHART_COLORS[i])
            pt.format.line.fill.solid()
            pt.format.line.fill.fore_color.rgb = _rgb(SURFACE)
            pt.format.line.width = Pt(1.55)
        return
    _normalize_axis_ids(chart)
    _align_plot(chart)
    for axis in (chart.category_axis, chart.value_axis):
        axis.has_major_gridlines = axis.has_minor_gridlines = False
        axis.major_tick_mark = axis.minor_tick_mark = XL_TICK_MARK.NONE
        axis.tick_label_position = XL_TICK_LABEL_POSITION.NONE
        axis.format.line.fill.background()
        axis.visible = False
    chart.value_axis.minimum_scale = 0
    # Narrow bars get an adjacent, measured amount column. PowerPoint may split
    # a decimal between lines even when the native chart has ample headroom.
    detail = figure["kind"] == "detail"
    if detail:
        headroom = 1.06
    elif companion:
        headroom = max(1.4, bounds[2]/(bounds[2]-.96))
    else:
        headroom = 1.57 if bounds[2] < 3.3 else 1.40
    chart.value_axis.maximum_scale = max(source["values"]) * headroom
    plot.gap_width = 155 if detail else 70
    _paint(series, TECH_BLUE)
    for i, value in enumerate(source["values"]):
        accents = (TECH_BLUE, CHART_COLORS[4]) if companion else (PRIMARY, TECH_BLUE)
        _paint(series.points[i], accents[0] if value == max(source["values"]) else accents[1])
    if detail:
        plot.has_data_labels = False
        return
    plot.has_data_labels = True
    labels = plot.data_labels
    labels.show_value = True
    labels.position = XL_DATA_LABEL_POSITION.OUTSIDE_END
    labels.number_format = fmt
    _font(labels.font, 12, DEEP_PURPLE, True)


def verify_category_chart(chart, figure: dict) -> None:
    grid = category_grid(figure)
    ring = figure["kind"] == "breakdown"
    kind = XL_CHART_TYPE.DOUGHNUT if ring else XL_CHART_TYPE.BAR_CLUSTERED
    row = grid["series"][0]
    if (chart.chart_type != kind or len(chart.plots) != 1 or len(chart.series) != 1
            or [cat.label for cat in chart.plots[0].categories] != grid["periods"]
            or chart.series[0].name != row["label"] or list(chart.series[0].values) != row["values"]):
        raise ValueError("The category chart differs from its approved order, labels or amounts")
    if ring:
        for i in range(len(grid["periods"])):
            if chart.series[0].points[i].format.fill.fore_color.rgb != _rgb(CHART_COLORS[i]):
                raise ValueError("The category chart no longer agrees with its colour key")
    elif chart.value_axis.minimum_scale != 0 or chart.plots[0].has_data_labels != (figure["kind"] != "detail"):
        raise ValueError("The comparison chart requires a visible value and a zero baseline")
    verify_workbook(chart, grid)
