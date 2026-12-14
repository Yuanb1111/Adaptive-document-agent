"""Check complete stated flow dates against selected source cells before normalizing spellings."""
from datetime import date
import re

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count

_MONTHS = 'January February March April May June July August September October November December'.split()
_YEAR = r'(?:19|20)\d{2}'
_FLOW_DATE = re.compile(
    rf'\b(?P<duration>{"|".join(MONTH_COUNTS)}|1[0-2]|[1-9])\s+months?\s+ended\s+'
    rf'(?P<month>{"|".join(_MONTHS)})\s+(?P<day>\d{{1,2}}),?\s+'
    rf'(?P<years>{_YEAR}(?:,\s*{_YEAR})*(?:,?\s+and\s+{_YEAR})?)(?![\w-])', re.I)


def _column_closing(item, months, year, pages, dates):
    from adaptive_document_agent.agent.brief_period_geometry import table_flow_closings
    row, col = item.row_id, item.column_id
    annual = months == 'FY'
    types = {'generic', 'fiscal_year', 'annual_flow'} if annual else {'generic', 'interim_flow', 'interim_period'}
    if (row is None or col is None or row < 0 or col < 1
            or item.period_type not in types
            or item.period_basis.upper() not in {'', 'GENERIC', 'FY' if annual else f'{months}M'}):
        return None
    owned_closings = set()
    for evidence in item.evidence:
        page = pages.get(evidence.page)
        if page is None or not evidence.table_id or evidence.table_id != item.effective_table_id:
            continue
        tables = [t for t in page.tables if t.table_id == evidence.table_id and t.page == evidence.page]
        if len(tables) != 1:
            return None
        table = tables[0]
        if row >= len(table.rows) or col >= len(table.column_periods) or col >= len(table.headers):
            continue
        source = table.rows[row]
        if (source.alignment_status != 'resolved' or source.page != evidence.page or col >= len(source.cells)
                or source.cells[0] != evidence.row_label or source.cells[col] != item.raw_value
                or (evidence.column_label and evidence.column_label != table.headers[col])
                or table.column_periods[col] != item.period):
            continue
        key = (evidence.page, evidence.table_id)
        if key not in dates:
            dates[key] = table_flow_closings(page, table)
        owned_closings.update(day for duration, day in dates[key]
                              if duration == months and day[:4] == year)
    if len(owned_closings) == 1:
        closing = owned_closings.pop()
        if not item.period_end or item.period_end == closing:
            return closing

_CAPTION_PERIOD = re.compile(r'(?P<separator> — |; )(?P<label>(?P<months>1[0-2]|[1-9])M(?P<year>'
                             + _YEAR + r'))(?=(?: \((?:un)?audited\))?: )')


_FLOW_PAIR = re.compile(r'\bfrom (?P<kind>FY|(?:1[0-2]|[1-9])M)(?P<first>' + _YEAR
                        + r') to (?P=kind)(?P<last>' + _YEAR + r')(?![\w-])')


def flow_assurance_owners(prefix, closing, observations, result):
    """Identify a spelled flow window only through the original, aligned table cells."""
    match = re.search(r'\b(?:(?P<count>' + '|'.join(MONTH_COUNTS) +
                      r'|1[0-2]|[1-9]) months?|(?P<year>year)) ended\s+$', prefix, re.I)
    if not match or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', closing):
        return None
    months = 'FY' if match['year'] else month_count(match['count'].lower())
    label = ('FY' if months == 'FY' else f'{months}M') + closing[:4]
    rows = [o for o in observations if o.period == label]
    if result is None or not rows:
        return set()
    pages = {p.page_number:p for p in result.document.pages}
    cache = {}
    if any(_column_closing(o, months, closing[:4], pages, cache) != closing for o in rows):
        return set()
    return {o.audited_status for o in rows}


def expand_bound_flow_captions(text, members, result):
    """Spell out a caption's reporting window only when its original table fixes the closing date."""
    if result is None or not (_CAPTION_PERIOD.search(text) or _FLOW_PAIR.search(text)):
        return text
    pages = {page.page_number: page for page in result.document.pages}
    dates = {}
    def window(label, months, year):
        closings = {_column_closing(item, months, year, pages, dates)
                    for item in members if item.period == label}
        if len(closings) != 1 or None in closings:
            return None
        closing = date.fromisoformat(closings.pop())
        duration = 'year'
        if months != 'FY':
            count = next(word for word, number in MONTH_COUNTS.items() if number == months)
            duration = count + (' month' if months == 1 else ' months')
        return f"{duration} ended {_MONTHS[closing.month-1]} {closing.day}, {year}"

    def replace(match):
        wording = window(match['label'], int(match['months']), match['year'])
        return match['separator'] + wording if wording else match[0]

    def pair(match):
        kind = match['kind']
        duration = 'FY' if kind == 'FY' else int(kind[:-1])
        endpoints = [window(kind + year, duration, year) for year in (match['first'], match['last'])]
        return 'from the ' + ' to the '.join(endpoints) if all(endpoints) else match[0]

    return _FLOW_PAIR.sub(pair, _CAPTION_PERIOD.sub(replace, text))


_DISPLAY_PAIR = re.compile(
    r'\bfrom the (?P<duration>year|(?:' + '|'.join(MONTH_COUNTS) + r') months?) ended '
    r'[A-Za-z]+ \d{1,2}, (?P<first>' + _YEAR + r') to the (?P=duration) ended '
    r'[A-Za-z]+ \d{1,2}, (?P<last>' + _YEAR + r')(?![\w-])')


def normalize_bound_comparisons(text, members, result):
    """Only invert an exact display projection proved by both original table cells."""
    if result is not None and 'from ' in text and re.search(r'\bfrom \d{1,2} [A-Za-z]{3} \d{4} to ', text):
        from adaptive_document_agent.agent.closing_comparison import normalize_closing_interval
        text = normalize_closing_interval(text, members, result)
    if result is None or 'from the ' not in text:
        return text

    def checked(match):
        kind = 'FY' if match['duration'] == 'year' else f"{month_count(match['duration'].split()[0])}M"
        labels = f"from {kind}{match['first']} to {kind}{match['last']}"
        return labels if expand_bound_flow_captions(labels, members, result) == match[0] else match[0]

    return _DISPLAY_PAIR.sub(checked, text)


def normalize_bound_flow_dates(text, members, result):
    """Only the numeric-check copy changes. Unsupported phrases retain all original tokens."""
    text = normalize_bound_comparisons(text, members, result)
    if result is None or not _FLOW_DATE.search(text):
        return text
    pages = {page.page_number: page for page in result.document.pages}
    dates = {}

    def replace(match):
        months = month_count(match['duration'])
        month = _MONTHS.index(match['month'].capitalize()) + 1
        periods = []
        for year in re.findall(_YEAR, match['years']):
            try:
                closing = date(int(year), month, int(match['day'])).isoformat()
            except ValueError:
                return match[0]
            label = f'{months}M{year}'
            owners = [item for item in members if item.period == label]
            if not owners or not all(_column_closing(item, months, year, pages, dates) == closing for item in owners):
                return match[0]
            periods.append(label)
        return ' and '.join(periods)

    return _FLOW_DATE.sub(replace, text)
