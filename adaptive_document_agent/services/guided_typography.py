"""Non-destructive Chinese paragraph breaks at the template body size."""

from dataclasses import dataclass
import re

from .text_capacity import _glyph_width, wrap_copy

# Source amounts, units, percentages and date fragments are one unbreakable word.
_WORDS = re.compile(
    r"[（(](?:未|已)[经經]?[审審][计計核][）)]|"
    r"\d{4}年\d{1,2}月(?:\d{1,2}日)?|\d{1,2}月\d{1,2}日|\d{4}-\d{2}-\d{2}|\d{4}[EF]|"
    r"(?:(?:人民币|港币|HK\$|US\$|RMB|CNY|USD|HKD|[$¥])\s*)?"
    r"(?:[-−+]?\d[\d,]*(?:\.\d+)?)(?:[％%]|(?:十亿|百万|千|万|亿)?(?:元人民币|港元|美元|元)"
    r"|亿元|万元|年|个月|月|日|万股|股|倍|个基点|\s*(?:thousand|million|billion|mn|bn))?"
    r"|[A-Za-z][A-Za-z0-9&./+_-]*|.", re.DOTALL)
_NO_START = set("，。！？；：、%％®™）】》”’』」…,.!?;:)]")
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
            if end < n and words[end - 1].endswith("日") and len(words[end]) > 1 and words[end][0] in "（(":
                # Prefer to keep a parenthetical status with the exact date
                # it qualifies whenever the existing line count permits.
                penalty += maximum ** 2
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


def revision_characters(text, width, lines):
    """Estimate copy space for the current script mix, allowing for unbreakable amounts."""
    advance = sum(_glyph_width(c, 16) for c in text)
    if not advance or not lines:
        return 0
    return int(.90 * (width - .14) * 72 * lines * len(text) / advance)


TEXT_LINE_LIMIT = 6
TEXT_LINE_BUDGET = 12
_MIN_LABEL_WIDTH = 1.24
_COMPACT_TEXT_WIDTH = round(11.52 - _MIN_LABEL_WIDTH, 3)
_WIDE_TEXT_WIDTH = round(12.33 - .25 - .15 - _MIN_LABEL_WIDTH, 3)
_STACKED_WIDTHS = (11.70, 12.08)


def stacked_text(width):
    """In a full-width row the label sits on its own line above the copy."""
    return width in _STACKED_WIDTHS


def text_columns(width):
    """Return label left, label width and body left in inches on the FOURIER master."""
    if stacked_text(width):
        left = .43 if width == _STACKED_WIDTHS[0] else .25
        return left, width, left
    if _COMPACT_TEXT_WIDTH < width <= _WIDE_TEXT_WIDTH:
        return .25, round(12.33 - .25 - .15 - width, 3), round(12.33 - width, 3)
    return .43, round(11.52 - width, 3), round(12.13 - width, 3)


def text_label_copy(label, body_width):
    """Wrap a short Han label in the two lines already reserved beside every point."""
    if stacked_text(body_width):
        return label
    if body_width == _WIDE_TEXT_WIDTH:
        # Both compact variants reserve the same label width.
        body_width = _COMPACT_TEXT_WIDTH
    if not label or body_width <= bottom_width_for(label):
        return label
    if not re.fullmatch(r"[\u3400-\u9fff]+", label):
        return label
    cut = min(int((_MIN_LABEL_WIDTH - .24) * 72 / 18), len(label) - 2)
    parts = (label[:cut], label[cut:])
    if any(not part or bottom_width_for(part) < body_width for part in parts):
        return label
    return "\v".join(parts)


def _column_measurement(texts, labels):
    """Use spare label space only when the original body column would overflow."""
    def measure(width):
        return tuple(max(2, body_lines(text, False, width=width)) for text in texts)

    lines = measure(9.09)
    if labels and (sum(lines) > TEXT_LINE_BUDGET or max(lines) > TEXT_LINE_LIMIT):
        width = min(bottom_width_for(label) for label in labels)
        if width > 9.09:
            lines = measure(width)
        # Keep the original gutter whenever possible. The compact column
        # is allowed only if every label still fits at 18 pt, without
        # breaking an identifier, a digit string or a punctuation mark.
        compact = _COMPACT_TEXT_WIDTH
        if ((sum(lines) > TEXT_LINE_BUDGET or max(lines) > TEXT_LINE_LIMIT)
                and all(label and (bottom_width_for(label) >= compact
                                   or "\v" in text_label_copy(label, compact)) for label in labels)):
            if width < compact:
                width, lines = compact, measure(compact)
            if sum(lines) > TEXT_LINE_BUDGET or max(lines) > TEXT_LINE_LIMIT:
                wider = measure(_WIDE_TEXT_WIDTH)
                if (sum(wider), max(wider)) < (sum(lines), max(lines)):
                    return _WIDE_TEXT_WIDTH, wider
        return width, lines
    return 9.09, lines


def text_measurement(texts, labels=(), *, title="", headline=""):
    """Try the original columns first, then a full-width row under a one-line label."""
    width, lines = _column_measurement(texts, labels)
    if (len(lines) != 3 or len(labels) != 3 or
            (sum(lines) <= TEXT_LINE_BUDGET and max(lines) <= TEXT_LINE_LIMIT) or
            not compact_header(title, headline)):
        return width, lines
    # Three labels and their gaps take 1.35 inches. Use the same 4.95 inch
    # region and line spacing as full-height exhibit commentary. Keep the
    # narrowest usable frame, or give the editor the best measured target.
    for candidate in _STACKED_WIDTHS:
        if not all(label and len(wrap_copy(label, candidate, 18)) == 1 for label in labels):
            continue
        counts = tuple(max(2, body_lines(text, False, width=candidate)) for text in texts)
        if sum(counts) <= TEXT_LINE_BUDGET and max(counts) <= TEXT_LINE_LIMIT:
            return candidate, counts
        if (sum(counts), max(counts)) < (sum(lines), max(lines)):
            width, lines = candidate, counts
    return width, lines


def text_frame(texts, labels=(), *, title="", headline=""):
    """Keep the point size and shared line budget at every supported column width."""
    width, lines = text_measurement(texts, labels, title=title, headline=headline)
    if len(lines) not in (2, 3) or max(lines) > TEXT_LINE_LIMIT or sum(lines) > TEXT_LINE_BUDGET:
        raise ValueError(f"Text paragraphs need {lines} lines at 16pt. Use at most {TEXT_LINE_LIMIT} lines per "
                         f"paragraph and {TEXT_LINE_BUDGET} in total. Keep the most material qualifications, names, "
                         "dates, units and scope. Aim for 90–120 characters in the longest comment.")
    if stacked_text(width):
        return width, ExhibitLayout(width, lines, top_shift=.35, single_spaced=True).heights
    # Preserve the original equally spaced rows whenever all comments fit them.
    if len(lines) == 2 or max(lines) <= 4:
        return width, (4.27 / len(lines),) * len(lines)
    spare = (4.27 - .33 * sum(lines) - .08 * len(lines)) / len(lines)
    return width, tuple(.08 + .33 * count + spare for count in lines)


def text_heights(texts):
    """Without labels the original template column is the only safe measurement."""
    return text_frame(texts)[1]


def displayed_text_frame(points, *, title="", headline=""):
    """Use the identical frame for the approved copy inventory and the rendered slide."""
    return text_frame([p["text"] for p in points], [p["label"] for p in points],
                      title=title, headline=headline)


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
    unit_width: float = 0.
    wide_side: bool = False
    table_label_width: float = 0.
    compact_labels: bool = False

    @property
    def side_budget(self):
        return 13 if self.compact_labels else 12

    @property
    def side_spacing(self):
        """Label height, body offset and total non-body height per row, in inches."""
        return (.33, .35, .37) if self.compact_labels else (.37, .40, .45)

    @property
    def lower_lines(self):
        return sum(max(2, n) for n in self.lines[1:])

    @property
    def assurance_width(self):
        return 6.8 - self.extra - (self.unit_width + .15 if self.unit_width else 0.)

    @property
    def fits(self):
        if self.compact_labels and (self.below or not self.single_spaced or not self.wide_side):
            return False
        if self.two_below:
            return (self.single_spaced and self.below and self.top_shift == .35
                    and len(self.lines) == 3 and self.lines[0] <= 7
                    and self.lower_lines <= (8 if self.unit_width else 7)
                    and self.lines[0] + self.lower_lines <= 14)
        if self.single_spaced:
            if self.top_shift != .35 or len(self.lines) != 3 or max(self.lines) > 6:
                return False
            if self.below:
                return self.lines[2] <= 4 and sum(self.lines[:2]) <= 10 and sum(self.lines) <= 13
            return sum(self.lines) <= self.side_budget
        if self.below:
            return (len(self.lines) == 3 and max(self.lines[:2]) <= 5
                    and sum(self.lines[:2]) <= (9 if self.top_shift and self.lines[2] <= 3 else 8)
                    and self.lines[2] <= (4 if self.top_shift else 3))
        if len(self.lines) == 3:
            return max(self.lines) <= 5 and sum(self.lines) <= (11 if self.top_shift else 10)
        return len(self.lines) == 2 and max(self.lines) <= 7 and sum(self.lines) <= 10

    @property
    def extra(self):
        if self.table_label_width:
            return round(1.94 - self.table_label_width, 3)
        # Never consume more of the plot than in the original dense chart.
        return round((CHART_TEXT_WIDTHS[-1] if self.wide_side else self.width) - 4.68, 3)

    @property
    def side_left(self):
        if self.table_label_width:
            return round(12.33 - self.width, 3)
        return 6.07 if self.wide_side else 7.56 - self.extra

    def width_for(self, index):
        return self.bottom_width if self.is_below(index) else self.width

    def is_below(self, index):
        return self.below and (index == 2 or self.two_below and index == 1)

    @property
    def bottom_label_width(self):
        return text_columns(self.bottom_width)[1]

    @property
    def bottom_shift(self):
        """Trade vertical space between the side column and full-width comment."""
        if self.two_below and self.unit_width:
            # The note sits next to the unit, above the chart. Keep at least
            # 1.98 inches for its plot, axes, data labels and legend.
            return .70 if self.lower_lines == 8 else .40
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
            top = 3.12 - self.bottom_shift if self.unit_width else 2.74
            return (top, .30 * max(2, self.lines[1]) + .09, .30 * max(2, self.lines[2]) + .03)
        if self.single_spaced:
            if self.below:
                available = 3.58 - self.bottom_shift
                spare = max(0., available - .90 - .30 * sum(self.lines[:2])) / 2
                sides = tuple(.45 + .30 * n + spare for n in self.lines[:2])
                return (*sides, max(.80, .30 * self.lines[2] + .05))
            # Keep 21.6 pt for every body line. Both frames end at 6.36,
            # at least .11 above the footer, with the chart unchanged.
            overhead = self.side_spacing[2]
            spare = .30 * (self.side_budget - sum(self.lines)) / 3
            return tuple(overhead + .30 * n + spare for n in self.lines)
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
    return max(9.09, round(11.52 - max(_MIN_LABEL_WIDTH, needed), 3))


def compact_header(title, headline):
    """Match the template's header measurement before using spare vertical space."""
    return bool(title and headline and len(wrap_copy(title, 8.91, 32)) == 1
                and len(wrap_copy(headline, 8.91, 18)) == 1)


def table_matrix(grid):
    return [[grid["unit"], *grid["periods"]], *[[s["label"], *s["raw"]] for s in grid["series"]]]


def table_cell_size(columns, text):
    return 11 if columns > 4 or len(text) > 10 else 12


def single_line_table(grid, *, label_width=1.94):
    """Use the native widths, fonts and cell margins. Never infer fit from row count alone."""
    if not grid or not grid["periods"] or not 1 <= len(grid["series"]) <= 5:
        return False
    widths = [label_width] + [4.89 / len(grid["periods"])] * len(grid["periods"])
    for row in table_matrix(grid):
        if len(row) != len(widths):
            return False
        for text, width in zip(row, widths):
            if len(wrap_copy(text, width - .09, table_cell_size(len(row), text))) != 1:
                return False
    return len(exhibit_note(grid["note"], 4.86 + label_width).split("\v")) <= 2


def two_below_width(grid, second_label, last_label):
    """Both labels must fit beside the same pair of full-width paragraphs."""
    if not second_label or not last_label or not single_line_table(grid):
        return None
    width = min(bottom_width_for(label) for label in (second_label, last_label))
    if all(len(wrap_copy(label, 11.52 - width, 18)) == 1 for label in (second_label, last_label)):
        return width
    return None


def table_frames(texts, grid, second_label, last_label):
    """Keep the full amount columns. Only lend unused space after checking every printed row."""
    bottom = two_below_width(grid, second_label, last_label)
    if not bottom or len(texts) != 3:
        return
    lower = tuple(body_lines(text, False, width=bottom) for text in texts[1:])
    for label_width in (0., 1.94, 1.54, 1.18):
        # The normal table comes first. For the closer variants the 12.5986 in
        # master allows .25 margin, row names, 4.89 data, .15 gutter and .2686 margin.
        if label_width and not single_line_table(grid, label_width=label_width):
            continue
        width = round(7.04 - label_width, 3) if label_width else 4.68
        first = body_lines(texts[0], True, width=width)
        yield ExhibitLayout(width, (first, *lower), below=True, bottom_width=bottom, top_shift=.35,
                            single_spaced=True, two_below=True, table_label_width=label_width)


CHART_TEXT_WIDTHS = (4.68, 5.10, 5.50, 5.70, 5.86)
_EXTENDED_CHART_WIDTH = 6.26
MAX_LABELS_ABOVE_COMMENT = 9
MAX_LABELS_ABOVE_TWO_COMMENTS = 6


def extended_side_frame(texts, display, grid, *, labels=()):
    """Use a closer full-height chart and commentary after ordinary frames fail."""
    if (display != "chart" or len(texts) != 3 or not grid or not grid.get("unit") or "note" not in grid
            or not grid.get("periods") or not grid.get("series")
            or any(not s.get("label") or len(s.get("raw", ())) != len(grid["periods"])
                   for s in grid["series"])):
        return None
    # The actual master is 12.5986 inches wide. From the left edge:
    # .25 margin + 5.67 chart + .15 gutter + 6.26 commentary + .2686 margin.
    width = _EXTENDED_CHART_WIDTH
    lines = tuple(body_lines(t, True, width=width) for t in texts)
    # A one-line header ends at 1.242. Moving just the commentary to
    # 1.35 allows 3 measured single-line labels and 13 full 16 pt lines.
    compact = (sum(lines) > 12 and len(labels) == 3
               and all(s and len(wrap_copy(s, width - .12, 18)) == 1 for s in labels))
    frame = ExhibitLayout(width, lines, single_spaced=True, top_shift=.35,
                          wide_side=True, compact_labels=compact)
    legend = 12 + sum(25 + sum(_glyph_width(c, 12) for c in s["label"]) for s in grid["series"])
    if legend > (6.85 - frame.extra) * 72:
        return None
    if len(exhibit_note(grid["note"], frame.assurance_width).split("\v")) > 2:
        return None
    return frame


def compact_chart_frames(texts, grid, second_label, last_label, *, first_label=None):
    """Measure two full-width comments only under a small single-legend-line chart."""
    if (not grid or len(texts) != 3 or not second_label or not last_label
            or not grid.get("unit") or "note" not in grid):
        return
    series, periods = grid["series"], grid["periods"]
    if (not 1 <= len(series) * len(periods) <= MAX_LABELS_ABOVE_TWO_COMMENTS
            or any(not s.get("label") or len(s.get("raw", ())) != len(periods) for s in series)):
        return

    def points(text, size):
        return sum(_glyph_width(c, size) for c in text)

    if (any(points(p, 11) > 108 for p in periods)
            or any(points(v, 11) > 76 for s in series for v in s["raw"])):
        return
    legend = sum(points(s["label"], 12) + 25 for s in series) + 12
    unit = round(points(grid["unit"], 16) / 72 + .27, 3)
    bottom = min(bottom_width_for(s) for s in (second_label, last_label))
    if any(len(wrap_copy(s, 11.52 - bottom, 18)) != 1 for s in (second_label, last_label)):
        return
    first = [(w, body_lines(texts[0], True, width=w)) for w in CHART_TEXT_WIDTHS]
    # Preserve the original label column and plot. Try existing frames first.
    wide = round(bottom + _WIDE_TEXT_WIDTH - _COMPACT_TEXT_WIDTH, 3)
    options = (bottom, wide) if wide > _COMPACT_TEXT_WIDTH else (bottom,)
    lower_frames = [(w, tuple(max(2, body_lines(s, False, width=w)) for s in texts[1:])) for w in options]

    def frames(top):
        for lower_width, lower in lower_frames:
            for width, count in top:
                frame = ExhibitLayout(width, (count, *lower), below=True, bottom_width=lower_width,
                                      top_shift=.35, single_spaced=True, two_below=True, unit_width=unit,
                                      wide_side=width == _EXTENDED_CHART_WIDTH)
                if (legend <= (6.85 - frame.extra) * 72
                        and points(grid["note"], 10) + 14 <= frame.assurance_width * 72):
                    yield frame

    yield from frames(first)
    # Reuse the full-height chart margins above the two measured lower
    # rows. Their widths, line heights and total line limits do not change.
    width = _EXTENDED_CHART_WIDTH
    if first_label and len(wrap_copy(first_label, width - .12, 18)) == 1:
        yield from frames([(width, body_lines(texts[0], True, width=width))])


def exhibit_layout(texts, display, *, last_label=None, chart_labels=0, title="", headline="",
                   first_label=None, second_label=None, table_grid=None):
    texts = tuple(texts)
    # Leave all five amount columns and their headers at their original width.
    widths = CHART_TEXT_WIDTHS if display == "chart" else (4.68,)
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
    if display != "chart" or chart_labels <= MAX_LABELS_ABOVE_COMMENT:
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
        if display == "table":
            for frame in table_frames(texts, table_grid, second_label, last_label):
                if frame.fits:
                    return frame
        if display == "chart" and table_grid and chart_labels == len(table_grid["series"]) * len(table_grid["periods"]):
            for frame in compact_chart_frames(texts, table_grid, second_label, last_label, first_label=first_label):
                if frame.fits:
                    return frame
        labels = (first_label, second_label, last_label)
        if extended := extended_side_frame(texts, display, table_grid, labels=labels):
            return extended
    return layout


def displayed_exhibit_layout(item):
    """Use the same page dimensions for approved soft wraps and native objects."""
    points, grid = item["points"], item["grid"]
    return exhibit_layout([p["text"] for p in points], item["display"], last_label=points[-1]["label"],
                          first_label=points[0]["label"], second_label=points[1]["label"], table_grid=grid,
                          chart_labels=len(grid["series"]) * len(grid["periods"]),
                          title=item["title"], headline=item["headline"])
