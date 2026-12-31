"""Render and read back two related native charts plus a shared interpretation."""
from .category_graphic import add_category_chart, verify_category_chart
from .category_layout import single_size
from .category_pages import Caption, place_captions, verify_captions
from .fourier_brand import PRIMARY, DEEP_PURPLE, MUTED
from .guided_exhibits import NATIVE_KIND, chart
from .guided_workbook import verify_workbook
from .paired_categories import category_pair
from .paired_layout import frame_for, measure_grids, measure_kinds, measure_title


def pair_geometry(item):
    frame = frame_for(item, item["pair"])
    if not frame:
        raise ValueError("Approved paired exhibits do not fit the slide")
    if frame.mode == "measures":
        bounds, captions = [], []
        grid = item["grid"]
        for i, g in enumerate(measure_grids(grid)):
            left = .39+i*6.085
            title = measure_title(g)
            captions.append(Caption(f"axis-{i}", title, left, frame.top+.19, 5.68, .375,
                                    single_size(title, 5.68, 17, 13), DEEP_PURPLE, True))
            bounds.append((f"chart:source-{i}", (left, frame.top+.46, 5.68, frame.height-.48)))
        note = "。".join(filter(None, (grid["note"], "两图纵轴刻度独立")))
    else:
        left, right, captions = category_pair(item, frame)
        bounds = [("chart:source-category", left), ("chart:source-companion", right)]
        figure = item["figure"]
        note = figure["note"]
        if frame.mode == "detail":
            note = "右图分项已计入左图，比例均以总额为基数。" + note
    x = .40
    for i, (p, text, n, width) in enumerate(zip(item["points"], frame.copies, frame.lines,
                                                frame.widths, strict=True)):
        h = n*frame.step
        captions += [
            Caption(f"comment-{i}", p["label"], x, frame.bottom+.26, width, .35,
                    single_size(p["label"], width, 16, 13), PRIMARY, True),
            Caption(f"copy-{i}", text, x, frame.bottom+.50+h/2, width, h, frame.size)]
        x += width+frame.gap
    if note:
        captions.append(Caption("note", note, .40, 6.245, 11.8, .26, single_size(note, 11.8, 10, 10), MUTED))
    return bounds, captions


def render_pair(slide, item, colors):
    bounds, captions = pair_geometry(item)
    if item["pair"] == "measures":
        grid = item["grid"]
        for sub, kind, (name, box) in zip(measure_grids(grid), measure_kinds(grid), bounds, strict=True):
            chart(slide, sub, colors, panel=(kind, name, box))
    else:
        f = item["figure"]
        add_category_chart(slide, f, bounds[0][1])
        add_category_chart(slide, f["companion"], bounds[1][1], companion=True)
    place_captions(slide, captions)


def verify_pair(slide, item):
    bounds, captions = pair_geometry(item)
    texts = verify_captions(slide, captions, bounds)
    plots = {s.name: s.chart for s in slide.shapes if s.has_chart}
    if set(plots) != {key for key, _ in bounds}:
        raise ValueError("One of the two approved charts is missing or misidentified")
    if item["pair"] == "measures":
        grid = item["grid"]
        for sub, kind, (name, _) in zip(measure_grids(grid), measure_kinds(grid), bounds, strict=True):
            ch = plots[name]
            row = sub["series"][0]
            if (ch.chart_type != NATIVE_KIND[kind] or len(ch.series) != 1
                    or [cat.label for cat in ch.plots[0].categories] != grid["periods"]
                    or ch.series[0].name != row["label"] or list(ch.series[0].values) != row["values"]
                    or not ch.plots[0].has_data_labels):
                raise ValueError("A paired financial chart differs from its approved source row")
            verify_workbook(ch, sub)
    else:
        f = item["figure"]
        verify_category_chart(plots["chart:source-category"], f)
        verify_category_chart(plots["chart:source-companion"], f["companion"])
    return texts
