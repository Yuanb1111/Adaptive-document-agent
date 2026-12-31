"""Measure related exhibits above a common row of independently cited findings."""
from dataclasses import dataclass
from math import floor

from .category_layout import width_of
from .guided_typography import balance, compact_header


@dataclass(frozen=True)
class PairFrame:
    mode: str
    top: float
    bottom: float
    widths: tuple[float, ...]
    gap: float
    copies: tuple[str, ...]
    size: int
    step: float

    @property
    def height(self):
        return self.bottom-self.top

    @property
    def width(self):
        return min(self.widths)

    @property
    def lines(self):
        return tuple(1+t.count("\v") for t in self.copies)


def _minimum(item, mode):
    if mode == "measures":
        return 2.78
    figure = item["figure"]
    n = len(figure["rows"]) + (1 if figure["aggregate"] else 0)
    if mode == "detail":
        return max(2.84, n*.34)
    return max(2.64, .69+.315*n)


def _wrap(point, width, size, limit):
    if width_of(point["label"], 13) > width-.055:
        return None
    text = balance(point["text"], width, size)
    if text.count("\v") >= limit or any(width_of(t, size) > width-.04 for t in text.split("\v")):
        return None
    return text


def _columns(points, size, limit):
    """Try even columns first. Give wide names and longer qualifications extra room if needed."""
    count = len(points)
    equal = (11.76-.38*(count-1))/count
    copies = tuple(_wrap(p, equal, size, limit) for p in points)
    if all(copies):
        return (equal,)*count, .38, copies
    gap = .26
    available = 11.82-gap*(count-1)
    if sum(width_of(p["text"], size) for p in points) > available*limit:
        return
    # Search on the wrapped lines themselves. A single technical name or date can take
    # substantially more space than a proportional split of the character counts suggests.
    minima = []
    for p in points:
        lo, hi = .70*equal, 1.40*equal
        if not _wrap(p, hi, size, limit):
            return
        for _ in range(10):
            mid = (lo+hi)/2
            if _wrap(p, mid, size, limit):
                hi = mid
            else:
                lo = mid
        minima.append(hi)
    spare = available-sum(minima)
    if spare < 0:
        return
    widths = tuple(w+spare/count for w in minima)
    copies = tuple(_wrap(p, w, size, limit) for p, w in zip(points, widths, strict=True))
    if all(copies):
        return widths, gap, copies


def frame_for(item, mode) -> PairFrame | None:
    """Use space left by actual copy. Never crop a sentence to make room for another plot."""
    top = 1.43 if compact_header(item["title"], item["headline"]) else 1.76
    points = item["points"]
    height = 6.075-top-_minimum(item, mode)-.50
    for size in (16, 15, 14):
        step = size*1.28/72
        limit = floor(height/step)
        if limit > 0 and (fit := _columns(points, size, limit)):
            widths, gap, copies = fit
            lines = max(1+s.count("\v") for s in copies)
            bottom = min(4.86, 6.075-lines*step-.50)
            return PairFrame(mode, top, bottom, widths, gap, copies, size, step)
    return None


def measure_grids(grid):
    """Two exclusive row selections on exactly the same signed period axis."""
    return [dict(grid, series=[row]) for row in grid["series"]]


def measure_kinds(grid):
    from .guided_exhibits import plot_kind
    return [plot_kind(g, 5.68) if index else "bar" for index, g in enumerate(measure_grids(grid))]


def measure_title(grid):
    return grid["series"][0]["label"] + "（" + grid["unit"] + "）"


def choose_pair(item):
    """The signed review packet and renderer must agree on the actual number of charts."""
    if item["display"] != "chart":
        return
    figure = item.get("figure")
    if figure:
        if not (second := figure.get("companion")):
            return
        mode = second["kind"]
        frame = frame_for(item, mode)
        if frame:
            from .paired_categories import category_pair
            try:
                category_pair(item, frame)
            except ValueError:
                if mode != "growth":
                    raise
            else:
                item["pair"] = mode
                return
        if mode == "growth":
            # All printed rates remain alongside the original values in the single view.
            del figure["companion"]
            return
        raise ValueError("Shorten the slide leads to three lines each. Retain the subitems, "
                         "move secondary details to cited notes or use detail_labels=[] with a reason.")
    grid = item.get("grid")
    if not grid or len(grid["series"]) != 2 or not 3 <= len(grid["periods"]) <= 5:
        return
    from .guided_exhibits import _horizontal
    for g in measure_grids(grid):
        if (_horizontal(g, 5.68) or width_of(measure_title(g), 16) >= 5.55
                or max(width_of(label, 11) for label in g["periods"]) > 4.43/len(g["periods"])):
            return
    if frame_for(item, "measures"):
        item["pair"] = "measures"
