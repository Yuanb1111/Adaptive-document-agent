"""Resolve centered period superheaders from PDF coordinates, never metric names."""

import re
from itertools import combinations

from .borderless_layout import SourceLine

_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_MONTHS = {name: i for i, name in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}
MONTH_COUNTS = {word: i for i, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"), 1)}
MONTH_DURATION = r"\b(" + "|".join(MONTH_COUNTS) + r"|1[0-2]|[1-9])\s*months?(?=\b|ended)"


def month_count(token: str) -> int:
    return int(token) if token.isdigit() else MONTH_COUNTS[token.casefold()]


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
        for tier in reversed(header_lines[max(0,i-5):i]):
            if not tier.strip() or len(tier) > 95 or tier.rstrip().endswith('.') or _YEAR.search(tier):
                break
            tiers.insert(0, tier)
        scope = ' '.join(tiers)
        if re.search(r'ended\s*/\s*as\s+(?:of|at)\b', scope, re.I):
            return True
        declared = {month_count(m[1]) for m in re.finditer(MONTH_DURATION, scope, re.I)}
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
    snapshot = bool(re.search(r"\bas\s+(?:of|at)\b", context)) and not re.search(r"year\s*ended", context)
    descriptors = []
    duration = re.compile(r"\b(year\s*ended|" + MONTH_DURATION + r")\b", re.I)
    date = re.compile(r"\b(" + "|".join(_MONTHS) + r")\s+(\d{1,2})\b", re.I)
    # A narrow column can put the number and "months ended" on separate
    # physical lines. Require both literal fragments to share a column.
    if not snapshot:
        for upper, lower in zip(tiers, tiers[1:]):
            count = re.fullmatch(r'\s*(?:for\s+the\s+)?(' + '|'.join(MONTH_COUNTS) + r'|1[0-2]|[1-9])\s*',
                                 upper.text, re.I)
            months = re.fullmatch(r'\s*months?(?:\s+ended)?\s*', lower.text, re.I)
            if count and months:
                a, b = upper.bounds(*count.span()), lower.bounds(*months.span())
                if a and b and abs(sum(a)-sum(b))/2 < gap*.35:
                    descriptors.append(((sum(a)+sum(b))/4, f'{month_count(count[1])}M'))
    for line in tiers:
        for match in (date if snapshot else duration).finditer(line.text):
            bounds = line.bounds(match.start(), match.end())
            if not bounds:
                return None
            # The whole phrase is centered, not just 'December 31' in 'As of ...'.
            start, end = match.span()
            nearby = [s for s in line.spans if s[0] < end and s[1] > start]
            if nearby:
                first = line.spans.index(nearby[0])
                last = line.spans.index(nearby[-1])
                while first > 0 and line.spans[first][2] - line.spans[first-1][3] < min(12, gap*.2):
                    first -= 1
                while last + 1 < len(line.spans) and line.spans[last+1][2] - line.spans[last][3] < min(12, gap*.2):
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
