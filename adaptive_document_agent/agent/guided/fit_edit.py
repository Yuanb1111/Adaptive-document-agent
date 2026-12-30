"""Narrow an overlong draft to measured paragraphs without deleting an author's words."""
from adaptive_document_agent.services.guided_typography import (
    TEXT_LINE_BUDGET, TEXT_LINE_LIMIT, body_lines, compact_header, two_below_width,
)


class LayoutError(ValueError):
    """The entire proposed page passed local checks apart from its measured line count."""

    def __init__(self, message, page, grid):
        super().__init__(message)
        self.page = page
        self.grid = grid


FIT_TASK = """
Shorten the latest proposal in previous. The original problem is now line capacity. The exact
fields to shorten and their individual line and character targets are in fit_targets. Use these
targets in place of the normal line budget. Return shorter text, never a truncated clause.
Keep all material conditions, dates, amounts, scope and citations. Compress repeated connective
phrases, combine comparable data under a shared date and unit, and avoid repeating numbers
already visible in the exhibit. Re-read the originals for every change. Do not reopen other
comments or select new rows. Keep the headline, labels and exhibit unchanged.
"""


def shortening_targets(error, title, editable):
    """Only reduce the scope when a complete layout can retain at least one comment verbatim."""
    page = error.page
    points = page.points
    if page.display == "text":
        lines = [max(2, body_lines(p.text, False)) for p in points]
        caps = [min(n, TEXT_LINE_LIMIT) for n in lines]
        shared = range(len(caps))
        total = TEXT_LINE_BUDGET
    elif page.display == "table" and len(points) == 3 and compact_header(title, page.headline):
        width = two_below_width(error.grid, points[1].label, points[2].label)
        if not width:
            return {}
        lines = [body_lines(points[0].text, True),
                 *(max(2, body_lines(p.text, False, width=width)) for p in points[1:])]
        caps = [min(lines[0], 7), *lines[1:]]
        shared, total = (1, 2), 7
    else:
        return {}
    allowed = [i for i in range(len(caps)) if
               {"page", "points", f"point_{i+1}"}.intersection(editable)]
    while sum(caps[i] for i in shared) > total:
        candidates = [i for i in shared if i in allowed and caps[i] > 2]
        if not candidates:
            return {}
        # Reduce the least fraction of the existing wording at each step.
        index = max(candidates, key=lambda i: ((caps[i]-1)/lines[i], caps[i]))
        caps[index] -= 1
    smaller = [i for i, n in enumerate(lines) if n > caps[i]]
    if len(smaller) == len(points) or any(i not in allowed or caps[i] < .6 * lines[i] for i in smaller):
        return {}
    return {f"point_{i+1}": dict(lines=caps[i], aim_characters=int(.93 * len(points[i].text) * caps[i] / lines[i]))
            for i in smaller}
