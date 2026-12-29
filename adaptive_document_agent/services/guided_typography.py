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


def text_heights(texts):
    """Share the original page budget while leaving a two-line minimum for labels."""
    lines = tuple(max(2, body_lines(text, False)) for text in texts)
    if len(lines) not in (2, 3) or max(lines) > 5 or sum(lines) > 12:
        raise ValueError(f"Text paragraphs need {lines} lines at 16pt. Use at most 5 lines per "
                         "paragraph and 12 in total. Keep the most material qualifications, names, "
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

    @property
    def fits(self):
        if self.below:
            return (len(self.lines) == 3 and max(self.lines[:2]) <= 5
                    and sum(self.lines[:2]) <= 8 and self.lines[2] <= 3 and sum(self.lines) <= 10)
        if len(self.lines) == 3:
            return max(self.lines) <= 4 and sum(self.lines) <= 9
        return len(self.lines) == 2 and max(self.lines) <= 7 and sum(self.lines) <= 10

    @property
    def extra(self):
        return self.width - 4.68

    def width_for(self, index):
        return 9.09 if self.below and index == 2 else self.width

    @property
    def bottom_shift(self):
        """Exchange one unused side line for one more line across the bottom of the page."""
        return .20 if self.below and self.lines[2] == 3 else 0.

    @property
    def heights(self):
        if not self.fits:
            raise ValueError("Exhibit commentary exceeds the shared line capacity")
        # A .40 inch label, .05 inch gap, and .33 inch per line leave room for
        # type ascenders and descenders even when one text block is longer.
        if self.below:
            # The third label sits beside its paragraph below both columns.
            spare = (3.58 - self.bottom_shift - 2 * .45 - .33 * sum(self.lines[:2])) / 2
            return (*(.45 + .33 * n + spare for n in self.lines[:2]), 1.04 if self.lines[2] == 3 else .80)
        if len(self.lines) == 3:
            spare = (4.38 - 3 * .45 - .33 * sum(self.lines)) / 3
            return tuple(.45 + .33 * n + spare for n in self.lines)
        first, second = self.lines
        above = min(4.27 - .45 - .33 * second, max(4.27 / 2, .45 + .33 * first))
        return above, 4.27 - above


def exhibit_layout(texts, display):
    texts = tuple(texts)
    # Leave all five amount columns and their headers at their original width.
    widths = (4.68, 5.10, 5.50, 5.70) if display == "chart" else (4.68,)
    for width in widths:
        layout = ExhibitLayout(width, tuple(body_lines(text, True, width=width) for text in texts))
        if layout.fits:
            return layout
    if len(texts) == 3:
        # A separate qualification can use the full bottom row without moving
        # it ahead of either earlier point or narrowing the original table.
        last = body_lines(texts[2], False)
        for width in widths:
            pair = tuple(body_lines(text, True, width=width) for text in texts[:2])
            alternate = ExhibitLayout(width, (*pair, last), below=True)
            if alternate.fits:
                return alternate
    return layout
