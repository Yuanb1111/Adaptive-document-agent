"""Paired category views: independently ranked endpoints and growth, or total and detail."""
from .category_layout import single_size, width_of
from .category_pages import Caption
from .fourier_brand import DEEP_PURPLE, MUTED, PRIMARY, TEXT, CHART_COLORS


def _comparison(f, frame):
    """Rows may rank differently. Repeat the category label on the second axis."""
    right = f["companion"]
    top = frame.top
    start = top+.69
    total = f["aggregate"]
    rows = f["rows"]
    step = (frame.bottom-start)/(len(rows)+bool(total))
    w = max(1.06, min(1.97, max(width_of(r[0], 13) for r in rows)+.09))
    x = .395
    left = x+w+1.21
    rx = 7.00
    chart2 = rx+w+.08
    title = f["title"]
    sub = "　".join(t for t in (f["basis"], f["unit"]) if t)
    end = rx-.36
    sw = width_of(sub, 11)+.15
    captions = [
        Caption("scope", title, x, top+.168, end-x-sw-.11, .35,
                single_size(title, end-x-sw-.11, 17, 13), DEEP_PURPLE, True),
        Caption("scope-unit", sub, end-sw, top+.166, sw, .28, 11, MUTED, False, "right"),
        Caption("growth", right["title"], rx, top+.168, 2.5, .35, 17, DEEP_PURPLE, True),
        Caption("horizon", right["interval"], 9.78, top+.166, 2.33, .28, 12, MUTED, False, "right"),
    ]
    hy = top+.517
    captions += [
        Caption("col-0", f["columns"][0], x, hy, w, .27, 11, MUTED),
        Caption("col-1", f["columns"][1], left-1.16, hy, .99, .27, 11, MUTED, False, "right"),
        Caption("col-2", f["columns"][2], left+.04, hy, 2.46, .27, 11, MUTED),
        Caption("col-3", f["columns"][0], rx, hy, w, .27, 11, MUTED),
        Caption("rate-unit", "增速（%）", chart2+.04, hy, 2.42, .27, 11, MUTED),
    ]
    for i, (label, base, amount, _) in enumerate(rows):
        y = start+(i+.5)*step
        single_size(amount, 1.01, 12, 12)
        captions += [
            Caption(f"cat-{i}", label, x, y, w, .305, single_size(label, w, 14, 10),
                    DEEP_PURPLE if not i else TEXT, not i),
            Caption(f"base-{i}", base, left-1.16, y, .99, .305, single_size(base, .99, 13, 10),
                    TEXT, False, "right")]
    rates = right["rows"]
    second = [(r[0], r[2]) for r in rates] + right["missing"]
    for i, (label, rate) in enumerate(second):
        y = start+(i+.5)*step
        captions.append(Caption(f"grow-label-{i}", label, rx, y, w, .305, single_size(label, w, 14, 10),
                                DEEP_PURPLE if not i else TEXT, not i))
        if i >= len(rates):
            captions.append(Caption(f"grow-missing-{i}", rate, chart2+.05, y, 1.53, .30, 12, MUTED))
        else:
            single_size(rate, .98, 12, 12)
    if total:
        y = frame.bottom-step/2
        for i, (value, x1, width, align) in enumerate([
                (total[0], x, w, "left"), (total[1], left-1.16, .99, "right"), (total[2], left+.04, 2.25, "left"),
                ("整体", rx, w, "left"), (total[3], chart2+.04, 1.54, "left")]):
            captions.append(Caption(f"total-{i}", value, x1, y, width, .312,
                                    single_size(value, width, 13, 10), DEEP_PURPLE, True, align))
    return (left, start, end-left, step*len(rows)), (chart2, start, 12.20-chart2, step*len(rates)), captions


def _allocation(f, frame):
    """Show a parent once in the whole. Its adjacent subitems keep the original denominator."""
    top = frame.top
    size = min(3.22, frame.height)
    cy = (frame.top+frame.bottom)/2
    cx = .29+size/2
    w = .476*size
    vw = .547*size
    value = f["aggregate"][0]
    captions = [
        Caption("centre-title", f["title"], cx-w/2, cy-size*.131, w, .25,
                single_size(f["title"], w, 12, 10), MUTED, False, "center"),
        Caption("centre-value", value, cx-vw/2, cy, vw, .39,
                single_size(value, vw, 21, 13), DEEP_PURPLE, True, "center"),
        Caption("centre-unit", f["unit"], cx-w/2, cy+size*.131, w, .25,
                single_size(f["unit"], w, 12, 10), MUTED, False, "center")]
    x = .39+size
    dy = frame.height/(1+len(f["rows"]))
    for i, (name, pct, amount) in enumerate([f["columns"], *f["rows"]]):
        y = top+(i+.5)*dy
        if i:
            captions.append(Caption(f"key-{i}", "●", x, y-.004, .2, .29, 14, CHART_COLORS[i-1], True))
        color = DEEP_PURPLE if i < 2 else TEXT
        rx = x+.245 if i else x
        captions += [
            Caption(f"cat-{i}", name, rx, y, 5.98-rx, .312, single_size(name, 5.98-rx, 13, 10),
                    color, i < 2),
            Caption(f"pct-{i}", pct, 6.03, y, .775, .306, single_size(pct, .775, 13, 10),
                    PRIMARY if i == 1 else color, True, "right"),
            Caption(f"val-{i}", amount if i else "金额", 6.91, y, 1.018, .306,
                    single_size(amount if i else "金额", 1.018, 13, 10), color, i < 2, "right")]
    right = f["companion"]
    rx = 8.29
    heading = right["title"]
    width = 3.84
    captions += [
        Caption("detail", heading, rx, top+.187, width, .375, single_size(heading, width, 16, 12),
                DEEP_PURPLE, True),
        Caption("detail-basis", "金额（"+f["unit"]+"）", rx, top+.552, 2.47, .27, 11, MUTED),
        Caption("detail-share", "占总额", 11.13, top+.552, .98, .27, 11, MUTED, False, "right")]
    start = top+.718
    pitch = (frame.bottom-start)/len(right["rows"])
    # All value bars occupy the same vertical slots. The row labels live to the left,
    # outside the editable chart rectangle, to keep both chart geometry and text verifiable.
    name_w = max(.76, min(1.24, max(width_of(r[0], 13) for r in right["rows"])+.09))
    for i, (name, pct, amount) in enumerate(right["rows"]):
        y = start+(i+.5)*pitch
        captions += [
            Caption(f"part-{i}", name, rx, y, name_w, .31, single_size(name, name_w, 13, 10), TEXT, True),
            Caption(f"sum-{i}", amount, 10.42, y, .77, .31, single_size(amount, .77, 13, 10),
                    DEEP_PURPLE, True, "right"),
            Caption(f"share-{i}", pct, 11.32, y, .79, .31, single_size(pct, .79, 13, 10),
                    DEEP_PURPLE, True, "right")]
    return ((.29, cy-size/2, size, size), (rx+name_w+.02, start, 10.395-rx-name_w-.02, frame.bottom-start),
            captions)


def category_pair(item, frame):
    if frame.mode == "growth":
        return _comparison(item["figure"], frame)
    return _allocation(item["figure"], frame)
