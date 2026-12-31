"""Find explicitly paired amounts and percentages in a printed list. Never infer missing shares."""
from collections.abc import Iterator
from decimal import Decimal
import re

from .figure_sources import (
    CURRENCY, NUMBER, SCALE, Candidate, Component, half_unit, number, span,
)
from .reading import Reading

_AMOUNT = re.compile(rf"(?<![\w.+−-])({CURRENCY})\s*({NUMBER})\s+({SCALE})\b", re.I)
_SHARE = re.compile(rf"(?<![\d.,+−-])({NUMBER})%")
_BULLET = re.compile(r"(?m)^([ \t]*)([•●▪◾]|\([0-9]{1,2}\)|[0-9]{1,2}[.)])(?!\S)")
# Unit amounts may follow the percentage, or precede it in a parenthetical qualification.
_LINK = re.compile(r"(?i)^[\s,，()（）]*(?:(?:of|the|estimated|total|net|proceeds|amount|or|approximately|"
                   r"about|representing|equivalent|to|of|available|funds|budget|capital|allocation|"
                   r"revenue|sales|costs?|expenses?|gross|value|investment)\b[\s,，()（）]*)*$")


def _unit(match: re.Match) -> str:
    return match[1].upper() + " " + match[3].lower()


def _paired(text: str) -> tuple[re.Match, re.Match] | None:
    money, percent = _AMOUNT.search(text), _SHARE.search(text)
    if not money or not percent:
        return None
    a, b = sorted([money, percent], key=lambda m: m.start())
    if (a.start() > 325 or b.start() - a.end() > 85 or not _LINK.fullmatch(text[a.end():b.start()])
            or re.search(r"[\d%]|(?:minus|negative|less than|up to|at least|maximum|minimum)\b",
                         text[:a.start()], re.I)):
        return None
    return money, percent


def _valid(total: Component, rows: list[Component], *, expanded=False) -> bool:
    """Reconcile both every printed share and the complete first-level schedule."""
    if not 2 <= len(rows) <= (11 if expanded else 8) or sum(number(c.rate) for c in rows) != 100:
        return False
    if not expanded and rows[0].ordinal and [c.ordinal for c in rows] != list(range(1, len(rows)+1)):
        return False
    whole = number(total.amount)
    if whole <= 0 or len({c.original.casefold() for c in rows}) != len(rows):
        return False
    if abs(sum(number(c.amount) for c in rows) - whole) > (
            half_unit(total.amount) + sum(half_unit(c.amount) for c in rows)):
        return False
    for c in rows:
        share, amount = number(c.rate), number(c.amount)
        if not (0 < share < 100 and 0 < amount < whole):
            return False
        # Both independently rounded inputs must admit the printed percentage.
        tolerance = (half_unit(c.amount) + half_unit(total.amount) * share / 100
                     + half_unit(c.rate) * (whole + half_unit(total.amount)) / 100)
        if abs(whole * share / Decimal(100) - amount) > tolerance:
            return False
    return True


def _family(marker: str) -> str:
    return "numbered" if len(marker) > 1 else marker


def _marker_x(page, bullets: list[re.Match], family: str) -> list[float] | None:
    """Resolve the physical indent rather than the changing left margin of each text page."""
    if not getattr(page, "text_blocks", None):
        return None
    blocks = []
    for block in page.text_blocks:
        lines = block.get("lines") or [block]
        for index, line in enumerate(lines):
            item = _BULLET.match(line.get("text", "").lstrip())
            if item and _family(item[2]) == family:
                # A block can include multiple complete entries or just a marker and its words.
                text = " ".join(s["text"] for s in lines[index:index+8])
                blocks.append(dict(text=text, bbox=line.get("bbox")))
    if len(blocks) != len(bullets):
        return []
    positions = []
    for block, m in zip(blocks, bullets, strict=True):
        if not block.get("bbox"):
            return []
        left = "".join(block["text"].split())[:20]
        right = "".join(page.text[m.start():m.end()+140].split())
        if not left or not right.startswith(left):
            return []
        positions.append(round(float(block["bbox"][0]), 2))
    return positions


def _entries(reading: Reading, page: int) -> Iterator[tuple[tuple, tuple[str, Component] | None]]:
    text = reading.pages[page].text
    bullets = list(_BULLET.finditer(text))
    if not bullets:
        return
    positions = {}
    for family in sorted({_family(m[2]) for m in bullets}):
        local = [m for m in bullets if _family(m[2]) == family]
        xs = _marker_x(reading.pages[page], local, family)
        if xs == []:
            # An unresolved numbered footnote need not discard an independent bullet list.
            yield ("unresolved", family), None
            continue
        positions.update(zip(local, xs or [None] * len(local), strict=True))
    for i, m in enumerate(bullets):
        if m not in positions:
            continue
        ordinal = int(m[2].strip("().")) if len(m[2]) > 1 else None
        x = positions[m]
        marker = ("numbered" if ordinal else m[2], x if x is not None else len(m[1]), x is not None)
        stop = min(m.end() + 560, bullets[i + 1].start() if i + 1 < len(bullets) else len(text))
        body = text[m.end():stop]
        match = _paired(body)
        if not match:
            yield marker, None
            continue
        amount, share = match
        end = max(amount.end(), share.end())
        tail = re.split(r"(?:\n\s*\n|(?<=[.。;；])\s+)", body[end:], maxsplit=1)[0]
        original = " ".join((body[:end] + tail[:170]).split())
        source = span(reading, page, m.start(), m.end() + end + min(len(tail), 170))
        yield marker, (_unit(amount), Component(original, amount[2], source, rate=share[0],
                                               marker_x=x, ordinal=ordinal))


def _totals(reading: Reading, allowed: set[int], start: Component, unit: str) -> Iterator[Component]:
    for page in (start.source.page - 1, start.source.page):
        if page not in allowed:
            continue
        t = reading.pages[page].text
        end = start.source.start if page == start.source.page else len(t)
        for m in _AMOUNT.finditer(t, max(0, end - 1800), end):
            if _unit(m) != unit or _SHARE.search(t[max(0, m.start()-58):m.start()]):
                continue
            lo = max(0, m.start()-128)
            hi = min(end, m.end()+70)
            yield Component(" ".join(t[lo:hi].split()), m[2], span(reading, page, lo, hi))


def _detail(reading, rows, total, unit, marker):
    """Bind an optional second view only between two physical top-level markers.

    Reading order alone is not a hierarchy. Require an unambiguous inner indent,
    a complete same-level list, the parent's subtotal and the original denominator.
    """
    if not marker[2]:
        return {}
    largest = max(range(len(rows)), key=lambda i: number(rows[i].rate))
    if largest+1 == len(rows):
        return {}
    parent, after = rows[largest], rows[largest+1]
    a, b = parent.source, after.source
    entries = []
    for page in range(a.page, b.page+1):
        for key, part in _entries(reading, page):
            if key[0] == "unresolved" and key[1] == marker[0]:
                return {}
            if not part or key[0] != marker[0] or not key[2]:
                continue
            pos = (page, part[1].source.start)
            if (a.page, a.start) < pos < (b.page, b.start):
                entries.append((key[1], *part))
    if not entries or min(e[0] for e in entries) < marker[1]+4:
        return {}
    indent = min(e[0] for e in entries)
    children = [c for x, curr, c in entries if x == indent and curr == unit]
    if (entries[0][0] != indent or any(curr != unit for x, curr, _ in entries if x == indent)
            or not 2 <= len(children) <= 4
            or sum(number(c.rate) for c in children) != number(parent.rate)
            or abs(sum(number(c.amount) for c in children)-number(parent.amount)) >
               half_unit(parent.amount) + sum(half_unit(c.amount) for c in children)
            or (children[0].ordinal and [c.ordinal for c in children] != list(range(1, len(children)+1)))
            or not _valid(total, [*children, *rows[:largest], *rows[largest+1:]], expanded=True)):
        return {}
    return dict(parent_index=largest, children=tuple(children))


def breakdowns(reading: Reading, allowed: set[int]) -> Iterator[Candidate]:
    """Only accept a single contiguous same-unit list with a unique explicit denominator."""
    groups: dict[tuple, list] = {}
    unresolved = {}
    for page in sorted(allowed):
        for marker, item in _entries(reading, page):
            if marker[0] == "unresolved":
                unresolved.setdefault(marker[1], set()).add(page)
                continue
            groups.setdefault(marker, []).append((page, item))
    for marker, entries in groups.items():
        checked = allowed - unresolved.get(marker[0], set())
        for i, (page, entry) in enumerate(entries):
            if not entry:
                continue
            unit, first = entry
            if i and entries[i-1][1] and entries[i-1][1][0] == unit and entries[i-1][0] == page:
                continue
            rows = []
            for n, part in entries[i:i+9]:
                if not part or part[0] != unit or n > page + 7 or not set(range(page, n+1)) <= checked:
                    break
                rows.append(part[1])
                if sum(number(r.rate) for r in rows) >= 100:
                    break
            if not 2 <= len(rows) <= 8 or sum(number(r.rate) for r in rows) != 100:
                continue
            if not marker[2] and rows[-1].source.page != page and any(
                    k[0] == marker[0] and k != marker and any(page <= n <= rows[-1].source.page for n, _ in values)
                    for k, values in groups.items()):
                continue
            stop = i + len(rows)
            if stop < len(entries):
                after, next_entry = entries[stop]
                last = rows[-1].source
                if next_entry and next_entry[0] == unit and after <= last.page + 1:
                    # An additional same-level allocation is not a nested detail just
                    # because the preceding rows already add up to 100% at a page turn.
                    prefix = reading.pages[after].text[:next_entry[1].source.start]
                    if after == last.page or not any(_unit(m) == unit for m in _AMOUNT.finditer(prefix)):
                        continue
            totals = [total for total in _totals(reading, allowed, first, unit) if _valid(total, rows)]
            if len(totals) == 1:
                yield Candidate("breakdown", unit, tuple(rows), (), total=totals[0],
                                **_detail(reading, rows, totals[0], unit, marker))
