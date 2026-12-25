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
