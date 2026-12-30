"""Non-destructive Chinese paragraph breaks at the template body size."""

from dataclasses import dataclass
import re

from .text_capacity import _glyph_width, wrap_copy

# Source amounts, units, percentages and date fragments are one unbreakable word.
_WORDS = re.compile(
    r"\d{4}年\d{1,2}月(?:\d{1,2}日)?|\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2}|\d{4}[EF]|"
    r"(?:(?:人民币|港币|HK\$|US\$|RMB|CNY|USD|HKD|[$¥])\s*)?"
    r"(?:[-−+]?\d[\d,]*(?:\.\d+)?)(?:[％%]|(?:十亿|百万|千|万|亿)?(?:元人民币|港元|美元|元)"
    r"|亿元|万元|年|个月|月|日|万股|股|倍|个基点|\s*(?:thousand|million|billion|mn|bn))?"
    r"|[A-Za-z][A-Za-z0-9&./+_-]*|.", re.DOTALL)
_NO_START = set("，。！？；：、%％）】》”’』」…,.!?;:)]")
_NO_END = set("（《【“‘「『([")


def balance(text, width, size):
    """Minimize ragged line ends without modifying any original character or value."""
    maximum = (width - .14) * 72
    words = _WORDS.findall(text)
    if not words or not re.search(r"[\u3400-\u9fff]", text):
        return text
    weights = [sum(_glyph_width(c, size) for c in word) for word in words]
    if any(w > maximum for w in weights):
        return text
    # Optimize line count first, then the distribution of free space. Prefer
    # natural clause breaks over splitting two adjacent Chinese characters.
    n = len(words)
    best = {n: (0, 0.0, ())}
    for start in reversed(range(n)):
        taken = 0.0
        for end in range(start + 1, n + 1):
            taken += weights[end - 1]
            if taken > maximum:
                break
            if end not in best or words[end - 1][-1] in _NO_END:
                continue
            if end < n and (words[end][0] in _NO_START or words[end].isspace()):
                continue
            count, score, offsets = best[end]
            penalty = (maximum - taken) ** 2
            if words[end - 1][-1] in "。！？，；、":
                penalty -= size ** 2 * 2
            choice = (count + 1, score + penalty, (end, *offsets))
            if start not in best or choice < best[start]:
                best[start] = choice
    if 0 not in best:
        return text
    end_positions = best[0][2]
    lines = ["".join(words[i:j]) for i, j in zip((0, *end_positions), end_positions)]
    return "\v".join(lines)


def point_copy(text, has_visual, *, width=None):
    return balance(text, width or (4.68 if has_visual else 9.09), 16)


def exhibit_note(text, box_width=6.8):
    """Keep the audit marker with its explanation and put date qualifications on one line."""
    width = (box_width - .14) * 72
    advances = [0.]
    for char in text:
        advances.append(advances[-1] + _glyph_width(char, 10))
    if advances[-1] <= width:
        return text
    cuts = [(abs(advances[-1] - 2 * advances[i]), i) for i in range(1, len(text))
            if text[i-1] == "。" and max(advances[i], advances[-1] - advances[i]) <= width]
    if not cuts:
        return balance(text, box_width, 10)
    _, cut = min(cuts)
    return text[:cut] + "\v" + text[cut:]


def body_lines(text, has_visual, *, width=None):
    """Measure the actual reader copy including explicit soft wraps."""
    width = width or (4.68 if has_visual else 9.09)
    return sum(len(wrap_copy(line, width, 16))
               for line in point_copy(text, has_visual, width=width).split("\v"))


TEXT_LINE_LIMIT = 6
TEXT_LINE_BUDGET = 12


def text_heights(texts):
    """Share the original page budget while leaving a two-line minimum for labels."""
    lines = tuple(max(2, body_lines(text, False)) for text in texts)
    if len(lines) not in (2, 3) or max(lines) > TEXT_LINE_LIMIT or sum(lines) > TEXT_LINE_BUDGET:
        raise ValueError(f"Text paragraphs need {lines} lines at 16pt. Use at most {TEXT_LINE_LIMIT} lines per "
                         f"paragraph and {TEXT_LINE_BUDGET} in total. Keep the most material qualifications, names, "
                         "dates, units and scope. Aim for 90–120 characters in the longest comment.")
    # Preserve the original equally spaced rows whenever all comments fit them.
    if len(lines) == 2 or max(lines) <= 4:
        return (4.27 / len(lines),) * len(lines)
    spare = (4.27 - .33 * sum(lines) - .08 * len(lines)) / len(lines)
    return tuple(.08 + .33 * count + spare for count in lines)


@dataclass(frozen=True)
class ExhibitLayout:
    """Allocate a shared 16 pt line budget, never squeeze a table or truncate a paragraph."""
    width: float
    lines: tuple[int, ...]
    below: bool = False
    bottom_width: float = 9.09
    top_shift: float = 0.
    single_spaced: bool = False
    two_below: bool = False

    @property
    def fits(self):
        if self.two_below:
            return (self.single_spaced and self.below and self.top_shift == .35
                    and len(self.lines) == 3 and self.lines[0] <= 7
                    and sum(max(2, n) for n in self.lines[1:]) <= 7)
        if self.single_spaced:
            if self.top_shift != .35 or len(self.lines) != 3 or max(self.lines) > 6:
                return False
            if self.below:
                return self.lines[2] <= 4 and sum(self.lines[:2]) <= 10 and sum(self.lines) <= 13
            return sum(self.lines) <= 12
        if self.below:
            return (len(self.lines) == 3 and max(self.lines[:2]) <= 5
                    and sum(self.lines[:2]) <= (9 if self.top_shift and self.lines[2] <= 3 else 8)
                    and self.lines[2] <= (4 if self.top_shift else 3))
        if len(self.lines) == 3:
            return max(self.lines) <= 5 and sum(self.lines) <= (11 if self.top_shift else 10)
        return len(self.lines) == 2 and max(self.lines) <= 7 and sum(self.lines) <= 10

    @property
    def extra(self):
        return self.width - 4.68

    def width_for(self, index):
        return self.bottom_width if self.is_below(index) else self.width

    def is_below(self, index):
        return self.below and (index == 2 or self.two_below and index == 1)

    @property
    def bottom_label_width(self):
        # The two boxes share 11.52 inches plus the original .18 inch gutter.
        return round(11.52 - self.bottom_width, 3)

    @property
    def bottom_shift(self):
        """Trade vertical space between the side column and full-width comment."""
        if self.two_below:
            return .95
        if self.below and self.single_spaced:
            # Ten lines alongside and three below, or nine alongside and
            # four below. Both arrangements end at or before 6.37 inches.
            return -.02 if self.lines[2] == 4 else -.32
        if self.below and sum(self.lines[:2]) == 9:
            # A single-line header frees .35 inches. Lower the final comment
            # and keep .10 inches clear above the footer even at three lines.
            return -.23
        if self.below and (self.lines[2] == 4 or self.lines[2] == 3 and sum(self.lines[:2]) == 8):
            return .10
        return .20 if self.below and self.lines[2] == 3 else 0.

    @property
    def heights(self):
        if not self.fits:
            raise ValueError("Exhibit commentary exceeds the shared line capacity")
        if self.two_below:
            # Both lower text columns start after the unit/assurance note.
            # Allow a .06 in gap between them and .10 in before the footer.
            return (2.74, .30 * max(2, self.lines[1]) + .09, .30 * max(2, self.lines[2]) + .03)
        if self.single_spaced:
            if self.below:
                available = 3.58 - self.bottom_shift
                spare = max(0., available - .90 - .30 * sum(self.lines[:2])) / 2
                sides = tuple(.45 + .30 * n + spare for n in self.lines[:2])
                return (*sides, max(.80, .30 * self.lines[2] + .05))
            # 1.41 to 6.36 inches, leaving .11 above the footer. The label
            # and gutters keep their usual size. Each body line has 21.6 pt.
            spare = max(0., 4.95 - 3 * .45 - .30 * sum(self.lines)) / 3
            return tuple(.45 + .30 * n + spare for n in self.lines)
        # A .40 inch label, .05 inch gap, and .33 inch per line leave room for
        # type ascenders and descenders even when one text block is longer.
        if self.below:
            # The third label sits beside its paragraph below both columns.
            free = 3.58 - self.bottom_shift - 2 * .45 - .33 * sum(self.lines[:2])
            above = tuple(.45 + .33 * n + max(0, free) / 2 for n in self.lines[:2])
            return (*above, max(.80, .33 * self.lines[2] + .05))
        if len(self.lines) == 3:
            spare = max(0, 4.38 - 3 * .45 - .33 * sum(self.lines)) / 3
            return tuple(.45 + .33 * n + spare for n in self.lines)
        first, second = self.lines
        above = min(4.27 - .45 - .33 * second, max(4.27 / 2, .45 + .33 * first))
        return above, 4.27 - above


def bottom_width_for(label):
    """Leave a single 18 pt label with margin, keeping the right edge fixed."""
    if not label:
        return 9.09
    needed = sum(_glyph_width(c, 18) for c in label) / 72 + .24
    return max(9.09, round(11.52 - max(1.24, needed), 3))


def compact_header(title, headline):
    """Match the template's header measurement before using spare vertical space."""
    return bool(title and headline and len(wrap_copy(title, 8.91, 32)) == 1
                and len(wrap_copy(headline, 8.91, 18)) == 1)


def table_matrix(grid):
    return [[grid["unit"], *grid["periods"]], *[[s["label"], *s["raw"]] for s in grid["series"]]]


def table_cell_size(columns, text):
    return 11 if columns > 4 or len(text) > 10 else 12


def single_line_table(grid):
    """Use the native widths, fonts and cell margins. Never infer fit from row count alone."""
    if not grid or not grid["periods"] or not 1 <= len(grid["series"]) <= 5:
        return False
    widths = [1.94] + [4.89 / len(grid["periods"])] * len(grid["periods"])
    for row in table_matrix(grid):
        if len(row) != len(widths):
            return False
        for text, width in zip(row, widths):
            if len(wrap_copy(text, width - .09, table_cell_size(len(row), text))) != 1:
                return False
    return len(exhibit_note(grid["note"], 6.8).split("\v")) <= 2


def two_below_width(grid, second_label, last_label):
    """Both labels must fit beside the same pair of full-width paragraphs."""
    if not second_label or not last_label or not single_line_table(grid):
        return None
    width = min(bottom_width_for(label) for label in (second_label, last_label))
    if all(len(wrap_copy(label, 11.52 - width, 18)) == 1 for label in (second_label, last_label)):
        return width
    return None


def exhibit_layout(texts, display, *, last_label=None, chart_labels=0, title="", headline="",
                   second_label=None, table_grid=None):
    texts = tuple(texts)
    # Leave all five amount columns and their headers at their original width.
    widths = (4.68, 5.10, 5.50, 5.70) if display == "chart" else (4.68,)
    side = []
    for width in widths:
        layout = ExhibitLayout(width, tuple(body_lines(text, True, width=width) for text in texts))
        if layout.fits and (len(texts) != 3 or max(layout.lines) <= 4 and sum(layout.lines) <= 9):
            return layout
        side.append(layout)
    if len(texts) != 3:
        return layout
    # A chart with many data labels needs its full height. Never propose a
    # shorter chart to the author and then reject it at rendering time.
    bottom_options = []
    if display != "chart" or chart_labels <= 9:
        for bottom in dict.fromkeys((9.09, bottom_width_for(last_label))):
            last = body_lines(texts[2], False, width=bottom)
            bottom_options.extend((candidate, last, bottom) for candidate in side)
    # A single title and subtitle end at 1.242 inches in the master. A body
    # starting at 1.41 inches still clears both. Reserve the full header when
    # wrapping is needed or the caller has not supplied the actual text.
    for shift in ([0., .35] if compact_header(title, headline) else [0.]):
        extended = []
        for candidate, last, bottom in bottom_options:
            alternate = ExhibitLayout(candidate.width, (*candidate.lines[:2], last),
                                      below=True, bottom_width=bottom, top_shift=shift)
            if alternate.fits:
                if sum(alternate.lines[:2]) > 8:
                    extended.append(alternate)
                    continue
                return alternate
        for candidate in side:
            full = ExhibitLayout(candidate.width, candidate.lines, top_shift=shift)
            if full.fits:
                return full
        if extended:
            return extended[0]
    # Use this only after checking every ordinary spacing and bottom layout.
    # Preserve the full height of the chart, every value and the 16 pt type.
    if compact_header(title, headline):
        for candidate in side:
            dense = ExhibitLayout(candidate.width, candidate.lines, top_shift=.35, single_spaced=True)
            if dense.fits:
                return dense
        for candidate, last, bottom in bottom_options:
            dense = ExhibitLayout(candidate.width, (*candidate.lines[:2], last), top_shift=.35,
                                  below=True, bottom_width=bottom, single_spaced=True)
            if dense.fits:
                return dense
        # Leave all original columns and labels intact. With at most six
        # single-line rows a 2.10 in table still gives each row at least 25 pt.
        if display == "table" and (bottom := two_below_width(table_grid, second_label, last_label)):
            lines = (side[0].lines[0], *(body_lines(t, False, width=bottom) for t in texts[1:]))
            stacked = ExhibitLayout(side[0].width, lines, below=True, bottom_width=bottom,
                                    top_shift=.35, single_spaced=True, two_below=True)
            if stacked.fits:
                return stacked
    return layout


def displayed_exhibit_layout(item):
    """Use the same page dimensions for approved soft wraps and native objects."""
    points, grid = item["points"], item["grid"]
    return exhibit_layout([p["text"] for p in points], item["display"], last_label=points[-1]["label"],
                          second_label=points[1]["label"], table_grid=grid,
                          chart_labels=len(grid["series"]) * len(grid["periods"]),
                          title=item["title"], headline=item["headline"])
