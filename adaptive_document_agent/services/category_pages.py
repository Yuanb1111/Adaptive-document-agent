"""Native category pages for the fixed research frame. Geometry is shared with export QA."""
from __future__ import annotations

from dataclasses import dataclass

from pptx.enum.text import MSO_ANCHOR
from pptx.util import Inches, Pt

from .category_graphic import add_category_chart, verify_category_chart
from .category_layout import CategoryLayout, category_layout, single_size, width_of
from .fourier_brand import CHART_COLORS, DEEP_PURPLE, MUTED, PRIMARY, TEXT
from .pptx_export import _rgb


@dataclass(frozen=True)
class Caption:
    key: str
    text: str
    left: float
    center: float
    width: float
    height: float
    pt: int
    color: str = TEXT
    bold: bool = False
    align: str = "left"

    @property
    def bounds(self):
        extra = 5/72 if self.align == "right" else 0
        return self.left, self.center-self.height/2, self.width+extra, self.height


def _ranking(item: dict, frame: CategoryLayout) -> tuple:
    f = item["figure"]
    x = .40
    header = frame.top + .262
    left = x + frame.label_width + 1.32
    entries = len(f["rows"]) + int(bool(f["aggregate"]))
    start = frame.top + .954
    dy = (5.915-start) / entries
    bounds = (left, start, 6.54-left, dy*len(f["rows"]))
    title_pt = single_size(f["title"], 4.42, 17, 13)
    ux = x+width_of(f["title"], title_pt)+.23
    captions = [Caption("scope", f["title"], x, header, ux-x-.05, .39, title_pt, DEEP_PURPLE, True)]
    if f["basis"]:
        width = width_of(f["basis"], 11)+.16
        captions.append(Caption("basis", f["basis"], ux, header+.012, width, .29, 11, MUTED))
        ux += width
    captions.append(Caption("unit", f["unit"], ux, header+.012, 1.92, .29, 11, MUTED))
    hy = frame.top+.753
    col = f["columns"]
    captions += [Caption("col-0", col[0], x, hy, frame.label_width, .289, 12, MUTED),
                 Caption("col-1", col[1], left-1.25, hy, 1.06, .289, 12, MUTED, False, "right"),
                 Caption("col-2", col[2], left+.04, hy, 2.45, .289, 12, MUTED),
                 Caption("col-3", col[3], 6.40, hy, 1.30, .289, 12, MUTED, False, "right")]
    rows = [*f["rows"], *([f["aggregate"]] if f["aggregate"] else [])]
    for i, (name, base, forecast, rate) in enumerate(rows):
        cy = start+(i+.5)*dy
        total = i == len(f["rows"])
        strong = i == 0 or total
        captions += [Caption(f"cat-{i}", name, x, cy, frame.label_width, .31,
                             single_size(name, frame.label_width, 14, 10), DEEP_PURPLE if strong else TEXT, strong),
                     Caption(f"base-{i}", base, left-1.25, cy, 1.06, .31, single_size(base, 1.06, 13, 10),
                             DEEP_PURPLE if total else TEXT, total, "right"),
                     Caption(f"rate-{i}", rate, 6.59, cy, 1.11, .31, single_size(rate, 1.11, 13, 10),
                             DEEP_PURPLE, True, "right")]
        if total:
            captions.append(Caption("total", forecast, left+.04, cy, 2.8, .34, 14, DEEP_PURPLE, True))
    space = 6.06-frame.top-sum(frame.lines)*frame.step-len(item["points"])*.41
    gap = min(.63, space/len(frame.lines))
    y = frame.top + min(.115, gap/2)
    for i, (point, text, n) in enumerate(zip(item["points"], frame.copies, frame.lines, strict=True)):
        h = n*frame.step
        captions += [Caption(f"comment-{i}", point["label"], 8.055, y+.18, frame.width, .36,
                             single_size(point["label"], frame.width, 16, 13), PRIMARY, True),
                     Caption(f"copy-{i}", text, 8.055, y+.405+h/2, frame.width, h, frame.size)]
        y += h+.41+gap
    return bounds, captions


def _ring(item: dict, frame: CategoryLayout) -> tuple:
    f = item["figure"]
    size = frame.ring_bottom - frame.top
    cx, cy = 2.44, frame.top+size/2
    bounds = (cx-size/2, frame.top, size, size)
    # The three labels sit in the empty centre, never on the segments.
    width = min(2.15, size*.55)
    title_w = min(2.24, size*.48)
    captions = [
        Caption("centre-title", f["title"], cx-title_w/2, cy-.121*size, title_w, .26,
                single_size(f["title"], title_w, 13, 10), MUTED, False, "center"),
        Caption("centre-value", f["aggregate"][0], cx-width/2, cy, width, .46 if size > 3.1 else .40,
                single_size(f["aggregate"][0], width, min(28, int(size*6.9)), 13), DEEP_PURPLE, True, "center"),
        Caption("centre-unit", f["unit"], cx-title_w/2, cy+.121*size, title_w, .26,
                single_size(f["unit"], title_w, 13, 10), MUTED, False, "center")]
    dy = size/(len(f["rows"])+1)
    sizes = [15, 16, 15] if dy >= .40 else [14, 14, 14]
    x = 4.88
    for i, (name, pct, amount) in enumerate([f["columns"], *f["rows"]]):
        y = frame.top+(i+.5)*dy
        if i:
            captions.append(Caption(f"key-{i}", "●", x, y-.012, .26, .3, sizes[0]+1,
                                    CHART_COLORS[i-1], True, "center"))
        color = DEEP_PURPLE if i < 2 else TEXT
        captions += [Caption(f"cat-{i}", name, x+.4 if i else x, y, 3.68, .32,
                             single_size(name, 3.68, sizes[0]), color, i < 2),
                     Caption(f"pct-{i}", pct, 8.95, y, 1.03, .32, single_size(pct, 1.03, sizes[1]),
                             PRIMARY if i == 1 else DEEP_PURPLE, True, "right"),
                     Caption(f"val-{i}", amount, 10.08, y, 2.04, .32,
                             single_size(amount, 2.04, sizes[2]), color, i < 2, "right")]
    y = frame.ring_bottom+.036
    for i, (point, text, n) in enumerate(zip(item["points"], frame.copies, frame.lines, strict=True)):
        h = n*frame.step
        captions += [Caption(f"comment-{i}", point["label"], .43, y+frame.step/2, frame.label_width, .31,
                             single_size(point["label"], frame.label_width, 15, 12), PRIMARY, True),
                     Caption(f"copy-{i}", text, .57+frame.label_width, y+h/2, frame.width, h, frame.size)]
        y += h+.06
    return bounds, captions


def page_geometry(item: dict) -> tuple:
    frame = category_layout(item)
    if not frame.fits:
        raise ValueError("The category comments do not fit their approved frame")
    bounds, captions = (_ring if frame.ring else _ranking)(item, frame)
    if note := item["figure"]["note"]:
        captions.append(Caption("note", note, .415, 6.245, 11.8, .26, 10, MUTED))
    return bounds, captions


def render_category(slide, item: dict) -> None:
    bounds, captions = page_geometry(item)
    add_category_chart(slide, item["figure"], bounds)
    place_captions(slide, captions)


def place_captions(slide, captions):
    from .guided_render import _box
    for c in captions:
        _box(slide, "figure-"+c.key, c.text, *c.bounds, c.pt, c.color, c.bold, c.align, line_spacing=1.)
        tf = slide.shapes[-1].text_frame
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.margin_left = tf.margin_top = tf.margin_bottom = Pt(0)
        tf.margin_right = Pt(5 if c.align == "right" else 0)
        tf.word_wrap = False


def verify_category(slide, item: dict, chart) -> list[str]:
    """Bind the exact numeric text to its place and colour. A multiset alone misses swapped rows."""
    bounds, captions = page_geometry(item)
    verify_category_chart(chart, item["figure"])
    return verify_captions(slide, captions, [("chart:source-category", bounds)])


def verify_captions(slide, captions, charts):
    objects = {shape.name: shape for shape in slide.shapes}
    texts = []
    for key, expected in [*charts,
                          *(("composed:figure-"+c.key, c.bounds) for c in captions)]:
        shape = objects.get(key)
        if shape is None or (shape.left, shape.top, shape.width, shape.height) != tuple(map(Inches, expected)):
            raise ValueError("Changed category chart or row position")
    for c in captions:
        obj = objects["composed:figure-"+c.key]
        if obj.text != c.text or obj.text_frame.paragraphs[0].font.color.rgb != _rgb(c.color):
            raise ValueError("Category labels, figures or their colour key no longer agree")
        texts.append(c.text.replace("\v", ""))
    return texts
