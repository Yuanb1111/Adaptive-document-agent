"""Bind duration/date superheaders only to literal or proved spanned columns."""
from datetime import date
import re

from .period_header_geometry import MONTH_DURATION, month_count
from adaptive_document_agent.document_model.period_semantic_validator import MONTH_ABBR, MONTH_MAP

REFERENCE_HEADER = re.compile(r'(?i)^(?:notes?|references?|refs?\.?|附注|附註)$')
_AS_OF = re.compile(r'(?i)as\s+(?:of|at)\b')
_DATE_PART = re.compile(r'(?i)(?:([a-z]+)\s+(\d{1,2})|(\d{1,2})\s+([a-z]+)),?')


def _snapshot(text, year):
    """Accept an entire printed month and day, including leap-day checks."""
    parts = _DATE_PART.fullmatch(_AS_OF.sub('', text, count=1).strip())
    if not parts:
        return None
    month = MONTH_MAP.get((parts[1] or parts[4]).casefold())
    if not month:
        return None
    try:
        observed = date(int(year), month, int(parts[2] or parts[3]))
    except ValueError:
        return None
    return f'{observed.day} {MONTH_ABBR[month]} {year}'


def aligned_day_month_tier(above, below, year_row):
    """Keep each complete printed date over its own year instead of splitting a wide month."""
    columns = [i for i, v in enumerate(year_row) if i and re.fullmatch(r'(?:19|20)\d{2}', v or '')]
    years = [w for w in below.words if re.fullmatch(r'(?:19|20)\d{2}', w.text)]
    if (len(columns) < 2 or len(above.words) != 2 * len(columns)
            or [year_row[c] for c in columns] != [w.text for w in years]
            or any(v and not REFERENCE_HEADER.fullmatch(v) for i, v in enumerate(year_row) if i not in columns)
            or not -1 <= below.top - above.bottom <= above.size * 1.5):
        return None
    centers = [(w.left + w.right) / 2 for w in years]
    gap = min(b-a for a, b in zip(centers, centers[1:]))
    result = [''] * len(year_row)
    for c, x, first, last in zip(columns, centers, above.words[::2], above.words[1::2]):
        part = first.text + ' ' + last.text
        if (abs((first.left + last.right)/2 - x) > gap*.18 or last.right - first.left > gap
                or not _DATE_PART.fullmatch(part) or not _snapshot(part, year_row[c])):
            return None
        result[c] = part
    return result


def corner_year_tier(header, row):
    """A named stub can share a year tier with independently aligned date columns."""
    if (not header or len(row) < 3 or not row[0] or not all(
            re.fullmatch(r'(?:19|20)\d{2}', cell or '') for cell in row[1:])):
        return False
    # Require the date grammar in each column. Year-like amounts below a
    # unit row, an ordinary metric or a previous year row stay in the body.
    for column in range(1, len(row)):
        parts = [str(tier[column] or '').strip() for tier in header[-2:] if column < len(tier)]
        if not parts:
            return False
        current = _AS_OF.match(parts[-1])
        if current:
            suffix = parts[-1][current.end():].strip()
            if suffix and not _DATE_PART.fullmatch(suffix):
                return False
        elif not (len(parts) == 2 and _AS_OF.fullmatch(parts[0]) and _DATE_PART.fullmatch(parts[1])):
            return False
    return True


def qualified_source_periods(header, periods):
    descriptors = []
    for index, row in enumerate(header):
        for column, value in enumerate(row[1:], 1):
            text = str(value or '').strip()
            if re.match(r'(?i)^(?:for\s+the\s+)?years?\s+ended\b', text):
                descriptors.append((column, 'FY', text))
            elif match := re.match(r'(?i)^(?:for\s+the\s+)?' + MONTH_DURATION + r'\s*ended\b', text):
                descriptors.append((column, f'{month_count(match.group(1))}M', text))
            elif match := re.fullmatch(r'(?i)(?:for\s+the\s+)?' + MONTH_DURATION, text):
                # Only a continuation directly below this same printed span
                # supplies "ended". Never borrow the endpoint from a sibling.
                below = header[index+1] if index + 1 < len(header) else []
                tail = str(below[column] or '').strip() if column < len(below) else ''
                end = re.fullmatch(r'(?i)ended(?:\s+(.+))?', tail)
                if end and (not end[1] or _snapshot(end[1], periods.get(column, ''))):
                    descriptors.append((column, f'{month_count(match[1])}M', text + ' ' + tail))
            elif re.match(r'(?i)^as\s+(?:of|at)\b', text):
                # Only the next tier in this same (possibly explicitly
                # spanned) column can complete an isolated "As of".
                if _AS_OF.fullmatch(text) and index + 1 < len(header):
                    below = header[index + 1]
                    part = str(below[column] or '').strip() if column < len(below) else ''
                    if _DATE_PART.fullmatch(part):
                        text += ' ' + part
                descriptors.append((column, 'snapshot', text))
    if not descriptors:
        # A day/month on every dated column immediately followed by its year
        # is a literal calendar date. Do not expand a partial or flow heading.
        if (header and len(periods) >= 2 and not any(re.search(
                r'(?i)\b(?:ended|ending|years?|months?|quarters?|periods?)\b', str(cell or ''))
                for row in header[:-1] for cell in row[1:])):
            days = header[-1]
            if all(c < len(days) and _DATE_PART.fullmatch(days[c] or '')
                   and re.fullmatch(r'(?:19|20)\d{2}', year) for c, year in periods.items()):
                dated = {c: _snapshot(days[c], year) for c, year in periods.items()}
                if all(dated.values()):
                    return dated, None
        return periods, None
    qualified = dict(periods)
    for column, year in periods.items():
        if not re.fullmatch(r'(?:19|20)\d{2}', year):
            continue
        labels = set()
        for owner, basis, text in descriptors:
            if owner != column:
                continue
            if basis == 'snapshot':
                label = _snapshot(text, year)
                if not label:
                    continue
            else:
                label = basis + year
            labels.add(label)
        if len(labels) != 1:
            return {}, 'a period superheader has no unique aligned duration/date for each year column'
        qualified[column] = labels.pop()
    return qualified, None
