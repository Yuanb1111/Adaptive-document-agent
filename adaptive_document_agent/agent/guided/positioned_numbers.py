"""Page geometry for checking labels above a year axis when plain text lost their order."""
from collections import Counter
import re

from .positioned_headers import _lines


_YEAR = re.compile(r"(?:19|20)[0-9]{2}[AEFP]?")
_AMOUNT = re.compile(r"[-−+]?(\()?[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?[%％]?(?(1)\))")


def _center(item):
    return (item[1] + item[2]) / 2


def _printed(item):
    return [item[4], round(_center(item), 2), round(item[0], 2)]


def positioned_numbers(page):
    """Only expose coordinates, never infer the economic meaning or change the text layer."""
    tiers = _lines(page)
    records = []
    for i, axis in enumerate(tiers):
        if not 3 <= len(axis) <= 32 or not all(_YEAR.fullmatch(box[4]) for box in axis):
            continue
        centers = list(map(_center, axis))
        steps = [right - left for left, right in zip(centers, centers[1:])]
        gap = min(steps)
        if (gap < 10 or max(steps) > 1.15 * gap
                or len({x[4] for x in axis}) != len(axis)):
            continue
        top = min(item[0] for item in axis)
        labels = {}
        for row in reversed(tiers[:i]):
            if not row or top - row[0][0] > 320:
                break
            nearby = [v for v in row if centers[0] - gap * .45 < _center(v) < centers[-1] + gap * .45]
            if not nearby:
                continue
            if not all(_AMOUNT.fullmatch(v[4]) for v in nearby):
                break
            if all(_YEAR.fullmatch(v[4]) for v in nearby) and len(nearby) >= 3:
                break
            for item in nearby:
                col = min(range(len(axis)), key=lambda k: abs(centers[k] - _center(item)))
                if (col in labels or abs(centers[col] - _center(item)) > .15 * gap
                        or item[2] - item[1] > gap or item[3] > top):
                    labels = {}
                    break
                labels[col] = item
            if not labels:
                break
        if len(labels) != len(axis):
            continue
        items = [labels[k] for k in range(len(axis))]
        if max(x[0] for x in items) - min(x[0] for x in items) < 4:
            continue
        records.append(dict(year_labels=list(map(_printed, axis)), numbers_above=list(map(_printed, items))))
    return records


def _present(group, source):
    """A partial source packet cannot gain values from a neighbouring passage."""
    years, labels = group["year_labels"], group["numbers_above"]
    tokens = [label[0] for label in years]
    if " ".join(tokens) not in " ".join(source.split()):
        return False
    needed = Counter([*tokens, *(v[0] for v in labels)])
    return all(len(re.findall(r"(?<![\w.,])" + re.escape(t) + r"(?![\w.,%])", source)) >= n
               for t, n in needed.items())


def with_positions(reading, packet):
    """Share only the physical labels already present in the supplied research evidence."""
    axes = getattr(reading, "year_axes", {})
    unaligned = getattr(reading, "unaligned", set())
    if not axes and not unaligned:
        return packet
    sources = packet.get("originals", packet.get("original", []))
    provided = dict(sources) if isinstance(sources, dict) else {}
    pages = [] if isinstance(sources, dict) else sources
    for page in [*pages, *packet.get("full_pages", []), *packet.get("exhibit_pages", [])]:
        provided.update(page["passages"])
    caution = sorted(n for n in unaligned if any(provided.get(k) == v for k, v in reading.by_page[n].items()))
    if caution:
        packet = dict(packet, pages_with_unaligned_rows=caution)
    positions = []
    for number, groups in axes.items():
        excerpts = [text for key, text in reading.by_page[number].items() if provided.get(key) == text]
        if excerpts:
            source = "\n".join(excerpts)
            positions.extend(dict(page=number, **g) for g in groups if _present(g, source))
    return dict(packet, label_positions=positions) if positions else packet
