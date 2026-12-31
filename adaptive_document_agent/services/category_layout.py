"""Use the same physical budgets for a proposed category page, its corrections and export."""
from __future__ import annotations

from dataclasses import dataclass
from math import floor
from .guided_typography import balance, compact_header
from .text_capacity import _glyph_width


def width_of(text: str, size: float) -> float:
    return sum(_glyph_width(c, size) for c in text) / 72


def single_size(text: str, width: float, preferred: int, minimum: int = 11) -> int:
    for size in range(preferred, minimum-1, -1):
        if width_of(text, size) <= width - .055:
            return size
    raise ValueError(f"Shorten the chart label {text!r} to one line within {width:.2f} inches")


@dataclass(frozen=True)
class CategoryLayout:
    ring: bool
    width: float
    copies: tuple[str, ...]
    limit: int
    top: float
    label_width: float
    size: int

    @property
    def lines(self) -> tuple[int, ...]:
        return tuple(1+value.count("\v") for value in self.copies)

    @property
    def fits(self) -> bool:
        return sum(self.lines) <= self.limit

    @property
    def step(self) -> float:
        return self.size * 1.29 / 72

    @property
    def ring_bottom(self) -> float:
        return min(5.36, 6.07 - sum(self.lines)*self.step - len(self.lines)*.06)


def category_layout(item: dict) -> CategoryLayout:
    if item.get("pair"):
        from .paired_layout import frame_for
        frame = frame_for(item, item["pair"])
        return CategoryLayout(frame.mode == "detail", frame.width, frame.copies,
                              sum(frame.lines), frame.top, 0, frame.size)
    figure = item["figure"]
    ring = figure["kind"] == "breakdown"
    points = item["points"]
    top = 1.405 if compact_header(item["title"], item["headline"]) else 1.72
    if ring:
        labels = max(1.53, min(2.93, max(width_of(p["label"], 15) for p in points)+.14))
        width = 11.66-labels
        for p in points:
            single_size(p["label"], labels, 15, 12)
        for row in figure["rows"]:
            single_size(row[0], 3.68, 15)
        minimum = max(2.76, (len(figure["rows"])+1)*.336)
        room = 6.07 - .06*len(points) - minimum - top
    else:
        labels = max(1.23, min(2.04, max(width_of(r[0], 13) for r in figure["rows"])+.115))
        for row in figure["rows"]:
            single_size(row[0], labels, 13, 10)
            single_size(row[1], 1.06, 13, 10)
            single_size(row[3], 1.11, 13, 10)
            single_size(row[2], 1.04, 12, 12)
        single_size(figure["title"], 4.42, 17, 13)
        width = 4.18
        for p in points:
            single_size(p["label"], width, 16, 13)
        room = 6.06-top-.46*len(points)
    for size in (16, 15, 14):
        limit = floor(room / (1.29 * size / 72))
        copies = tuple(balance(p["text"], width, size) for p in points)
        if any(width_of(line, size) > width-.025 for t in copies for line in t.split("\v")):
            raise ValueError("Shorten an unbroken string to fit within the chart commentary area")
        frame = CategoryLayout(ring, width, copies, limit, top, labels, size)
        if frame.fits:
            if ring:
                diameter = frame.ring_bottom-frame.top
                for caption in (figure["title"], figure["unit"]):
                    single_size(caption, min(2.24, diameter*.48), 13, 10)
                single_size(figure["aggregate"][0], min(2.15, diameter*.55), min(28, int(diameter*6.9)), 13)
            return frame
    return frame


def figure_budget(item: dict, allowed: list[str]) -> dict:
    layout = category_layout(item)
    if item.get("pair"):
        return dict(previous_lines=list(layout.lines), max_lines_per_point=[max(layout.lines)]*len(layout.lines),
                    guidance="Retain the paired views. Each supporting paragraph sits below its own heading.")
    available = {i for i in range(len(layout.lines)) if
                 {"points", "page", f"point_{i+1}"}.intersection(allowed)}
    locked = sum(lines for i, lines in enumerate(layout.lines) if i not in available)
    return dict(previous_lines=list(layout.lines), last_below_exhibit=layout.ring,
                max_lines_per_point=[layout.limit-len(layout.lines)+1]*len(layout.lines),
                shared_lines_for_editable_points=layout.limit-locked,
                shared_limit="Use the complete exhibit in place of a prose list. Keep short comments and scenario qualifiers.")
