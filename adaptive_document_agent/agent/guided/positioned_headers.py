"""Recover the reading order of staggered duration labels from original PDF lines."""
from itertools import groupby
from math import isfinite


def _lines(page):
    boxes = []
    for block in getattr(page, "text_blocks", ()):
        for line in block.get("lines", ()):
            box, text = line.get("bbox"), line.get("text", "").strip()
            if not text or not box or len(box) != 4 or not all(isfinite(x) for x in box):
                continue
            left, top, right, bottom = box
            if right > left and bottom > top:
                boxes.append((top, left, right, bottom, text))
    tiers = []
    for line in sorted(boxes):
        if not tiers or line[0] - tiers[-1][0][0] > 2:
            tiers.append([])
        tiers[-1].append(line)
    return [sorted(tier, key=lambda line: line[1]) for tier in tiers]


def _same_text(a, b):
    return "".join(a.split()) == "".join(b.split())


def positioned_tiers(page, raw, end, years, bases):
    """Offer only complete groups independently anchored by the printed year positions.

    A high right-hand heading can precede the left one in plain text. Require
    the same characters in the extracted table and the original line boxes.
    Keep the physical line order for the citation, separate from column order.
    """
    if len(years) < 2 or len(set(bases)) < 2:
        return
    tiers = _lines(page)
    for pos, year_row in enumerate(tiers):
        if [item[4] for item in year_row] != years:
            continue
        xs = [(item[1] + item[2]) / 2 for item in year_row]
        gap = min(b - a for a, b in zip(xs, xs[1:]))
        if gap <= 0:
            continue
        centers = []
        for _, indices in groupby(range(len(bases)), lambda index: bases[index]):
            group = [xs[i] for i in indices]
            centers.append(sum(group) / len(group))
        columns = [[] for _ in centers]
        physical = [" ".join(years)]
        for delta in range(1, min(6, pos, end) + 1):
            tier = tiers[pos - delta]
            distance = min(b[0] for b in tiers[pos - delta + 1]) - max(b[3] for b in tier)
            if not -2 <= distance <= 18:
                break
            line = " ".join(item[4] for item in tier)
            if not _same_text(line, raw[end - delta]):
                break
            physical.insert(0, line)
            assigned = set()
            for _, left, right, _, text in tier:
                owners = [j for j, x in enumerate(centers) if abs((left + right) / 2 - x) < .35 * gap]
                if len(owners) != 1 or owners[0] in assigned:
                    break
                assigned.add(owners[0])
                columns[owners[0]].insert(0, text)
            else:
                if all(columns):
                    yield end - delta, list(physical), [" ".join(group) for group in columns]
                continue
            break
