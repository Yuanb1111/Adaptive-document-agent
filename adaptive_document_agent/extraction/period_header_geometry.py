"""Resolve centered period superheaders from PDF coordinates, never metric names."""

import re
from datetime import date
from itertools import combinations

from .borderless_layout import SourceLine

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTHS = {name: i for i, name in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}
MONTH_COUNTS = {word: i for i, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 1)}
MONTH_DURATION = r"\b(" + "|".join(MONTH_COUNTS) + r"|1[0-2]|[1-9])\s*months?(?=\b|ended)"
_COUNT_TIER = re.compile(r"\s*(?:for\s+the\s+)?(" + "|".join(MONTH_COUNTS) + r"|1[0-2]|[1-9])\s*", re.I)
_MONTH_TIER = re.compile(r"\s*months?(?:\s+ended)?\s*", re.I)


def month_count(token: str) -> int:
    return int(token) if token.isdigit() else MONTH_COUNTS[token.casefold()]


def period_header_start(lines, year_index):
    """Include a split duration even when another column's label intervenes."""
    start = max(0, year_index - 4)
    for i in range(start, year_index):
        if _MONTH_TIER.fullmatch(lines[i]):
            for j in range(i - 1, max(-1, i - 4), -1):
                if _COUNT_TIER.fullmatch(lines[j]):
                    start = min(start, j)
    return start


def _split_duration(tiers, i, gap):
    """The number above 'months' must be unique in the same physical column."""
    lower = tiers[i]
    b = lower.bounds(0, len(lower.text))
    if not b:
        return None
    matches = []
    for upper in reversed(tiers[max(0, i-3):i]):
        a = upper.bounds(0, len(upper.text))
        if not a:
            return None
        if a[1] <= b[0] or a[0] >= b[1]:
            continue
        count = _COUNT_TIER.fullmatch(upper.text)
        if not count or abs(sum(a)-sum(b))/2 >= gap*.35:
            break
        if (upper.bottom is not None and lower.top is not None
                and not -1 <= lower.top - upper.bottom <= 12):
            break
        matches.append(((sum(a)+sum(b))/4, f'{month_count(count[1])}M'))
    return matches[0] if len(matches) == 1 else None


_AS_OF = re.compile(r"\bas\s+(?:of|at)\s+(" + "|".join(_MONTHS) + r")\s+(\d{1,2})\b,?", re.I)


def _underlined_groups(line, tokens, edges, anchors):
    """Bind each heading to one underline and each data column to one heading."""
    if line.bottom is None or not line.spans or not tokens:
        return None
    rules = {(edge["x0"], edge["x1"]) for edge in edges
             if edge.get("orientation") == "h" and -1 <= edge["top"] - line.bottom <= 6}
    groups = []
    for token in tokens:
        bounds = line.bounds(*token.span())
        if not bounds:
            return None
        matches = [(a, b) for a, b in rules if a - 1 <= bounds[0] and bounds[1] <= b + 1]
        if len(matches) != 1 or groups and matches[0][0] < groups[-1][1]:
            return None
        groups.append(matches[0])
    rights, centers, _ = anchors
    owners = []
    for right, center in zip(rights, centers):
        hits = [i for i, (a, b) in enumerate(groups) if a <= center <= right <= b + 1]
        if len(hits) != 1:
            return None
        owners.append(hits[0])
    # A missing column cannot borrow the last year merely because it is close.
    if set(owners) != set(range(len(groups))) or any(
            abs(rights[max(i for i, owner in enumerate(owners) if owner == j)] - end) > 2
            for j, (_, end) in enumerate(groups)):
        return None
    return owners


def crossed_snapshot_periods(dates: SourceLine, years: SourceLine, page, anchors) -> list[str] | None:
    """Intersect two independent printed spans, e.g. a shared day and a shared year."""
    if (not anchors or not dates.spans or not years.spans
            or dates.bottom is None or years.top is None or not 0 <= years.top - dates.bottom <= 18
            or _AS_OF.sub("", dates.text).strip() or _YEAR.sub("", years.text).strip()):
        return None
    days = list(_AS_OF.finditer(dates.text))
    labels = list(_YEAR.finditer(years.text))
    if not days or not labels:
        return None
    edges = getattr(page, "edges", ())
    upper = _underlined_groups(dates, days, edges, anchors)
    lower = _underlined_groups(years, labels, edges, anchors)
    if not upper or not lower or len(set(zip(upper, lower))) != len(upper):
        return None
    try:
        result = [date(int(labels[j][0]), _MONTHS[days[i][1].casefold()], int(days[i][2])).isoformat()
                  for i, j in zip(upper, lower)]
    except ValueError:
        return None
    return result if len(set(result)) == len(result) else None


def conflicting_period_header(header_lines, periods):
    """Identify a superheader that cannot support the stored column labels."""
    labels = [p for p in periods if p]
    if not labels or not any(re.fullmatch(r'FY\s*\d{4}', p, re.I) for p in labels):
        return False
    # Only the contiguous short heading tiers immediately preceding the years
    # own these columns. Nearby narrative or a different table is not proof.
    for i, line in enumerate(header_lines):
        if not re.fullmatch(r'\s*(?:(?:19|20)\d{2}\s*){2,}', line):
            continue
        tiers = []
        for tier in reversed(header_lines[max(0,i-7):i]):
            if not tier.strip() or len(tier) > 95 or tier.rstrip().endswith('.') or _YEAR.search(tier):
                break
            tiers.insert(0, tier)
        scope = ' '.join(tiers)
        if re.search(r'ended\s*/\s*as\s+(?:of|at)\b', scope, re.I):
            return True
        declared = {month_count(m[1]) for m in re.finditer(MONTH_DURATION, scope, re.I)}
        for pos, tier in enumerate(tiers):
            if _MONTH_TIER.fullmatch(tier):
                counts = [month_count(m[1]) for t in tiers[max(0,pos-3):pos] if (m := _COUNT_TIER.fullmatch(t))]
                if len(counts) != 1:
                    return True
                declared.update(counts)
        stored = {int(m[1]) for p in labels if (m := re.fullmatch(r'(\d{1,2})M\s*\d{4}', p, re.I))}
        if declared - stored - {12}:
            return True
    return False


def geometric_periods(headers: list[SourceLine], year_line: SourceLine, width: int) -> list[str] | None:
    """Assign contiguous year groups only when their centers match source headings.

    A heading centered over three years applies to that group, not merely the
    nearest year. Split-line interim headings are resolved by their duration
    phrase. Ambiguous, missing or prose-only geometry leaves periods unresolved.
    """
    matches = list(_YEAR.finditer(year_line.text))
    boxes = [year_line.bounds(m.start(), m.end()) for m in matches]
    if not boxes or len(boxes) > 24 or not all(boxes) or width % len(boxes):
        return None
    centers = [(a + b) / 2 for a, b in boxes]
    gap = min((b - a for a, b in zip(centers, centers[1:])), default=0)
    if gap <= 0:
        return None
    # Nearby short header tiers only: do not interpret dates in preceding prose.
    tiers = []
    for line in reversed(headers):
        if len(line.text) > 95 or line.text.endswith(".") or _YEAR.search(line.text):
            break
        tiers.insert(0, line)
    context = " ".join(line.text for line in tiers).casefold()
    snapshot = bool(re.search(r"\bas\s+(?:of|at)\b", context)) and not re.search(r"years?\s*ended", context)
    descriptors = []
    # PDF word extraction can join the whole duration (e.g. "Sixmonthsended").
    # The boundary belongs after the joined suffix, not between months and ended.
    duration = re.compile(r"\b(years?\s*ended|" + MONTH_DURATION + r"(?:ended)?)\b", re.I)
    date = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})\b", re.I)
    # A narrow column can put the number and "months ended" on separate
    # physical lines. Require both literal fragments to share a column.
    if not snapshot:
        for i, line in enumerate(tiers):
            if _MONTH_TIER.fullmatch(line.text):
                descriptor = _split_duration(tiers, i, gap)
                if not descriptor:
                    return None
                descriptors.append(descriptor)
    for line in tiers:
        headings = list((date if snapshot else duration).finditer(line.text))
        for i, match in enumerate(headings):
            bounds = line.bounds(match.start(), match.end())
            if not bounds:
                return None
            # The whole phrase is centered, not just 'December 31' in 'As of ...'.
            start, end = match.span()
            nearby = [s for s in line.spans if s[0] < end and s[1] > start]
            if nearby:
                first = line.spans.index(nearby[0])
                last = line.spans.index(nearby[-1])
                # A narrow gutter must not merge two explicit duration
                # groups. Keep the closing date with its own "ended".
                limit = min(12, gap*.2)
                if not snapshot and len(headings) > 1:
                    limit = min(limit, 5)
                while first > 0 and line.spans[first][2] - line.spans[first-1][3] < limit:
                    first -= 1
                while (last + 1 < len(line.spans)
                       and (i + 1 == len(headings) or line.spans[last+1][0] < headings[i+1].start())
                       and line.spans[last+1][2] - line.spans[last][3] < limit):
                    last += 1
                bounds = line.spans[first][2], line.spans[last][3]
            if snapshot:
                month, day = _MONTHS[match.group(1).casefold()], int(match.group(2))
                if not 1 <= day <= 31:
                    return None
                label = f"-{month:02d}-{day:02d}"
            else:
                token = (match.group(2) or "").casefold()
                label = "FY" if not token else f"{month_count(token)}M"
            item = ((bounds[0] + bounds[1]) / 2, label)
            if item not in descriptors:
                descriptors.append(item)
    descriptors.sort()
    count = len(descriptors)
    if not count or count > min(len(centers), 4):
        return None
    fits = []
    for breaks in combinations(range(1, len(centers)), count - 1):
        edges = (0, *breaks, len(centers))
        errors = [abs(sum(centers[a:b]) / (b-a) - x) / gap
                  for (a, b), (x, _) in zip(zip(edges, edges[1:]), descriptors)]
        if max(errors) <= .6:
            fits.append((sum(e*e for e in errors), edges))
    fits.sort()
    if not fits or (len(fits) > 1 and fits[1][0] - fits[0][0] < .08):
        return None
    labels = []
    for (a, b), (_, label) in zip(zip(fits[0][1], fits[0][1][1:]), descriptors):
        for match in matches[a:b]:
            value = match.group() + label if snapshot else label + match.group()
            labels.extend([value] * (width // len(matches)))
    return labels
