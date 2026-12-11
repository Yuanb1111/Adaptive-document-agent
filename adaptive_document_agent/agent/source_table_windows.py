"""Verify named reporting windows against the cited physical table header and year row."""
import re
from itertools import groupby

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
from adaptive_document_agent.services.calendar_claims import literal_calendar_dates


_YEAR = r'(?:19|20)\d{2}'
_YEAR_ROW = re.compile(rf'\s*(?:Notes?\s+)?{_YEAR}(?:\s+{_YEAR})+\s*', re.I)
_DURATION = r'(?:years?|(?:' + '|'.join(MONTH_COUNTS) + r'|1[0-2]|[1-9]) months?)'
_END = r'(?:[A-Za-z]+ \d{1,2}|\d{1,2} [A-Za-z]+)'
_HEADING = rf'(?:(?P<duration>{_DURATION}) ended|as (?:at|of)) (?P<end>{_END})'
_YEAR_LIST = rf'(?P<more>(?:\s*(?:,\s*(?:and\s+)?|\band\s+){_YEAR}\b)+)(?=\s*(?:[;:.)]|$))'
_WINDOW = re.compile(rf'\b{_HEADING},? (?P<year>{_YEAR})\b(?:{_YEAR_LIST})?', re.I)
_COMPACT_WINDOW = re.compile(rf'\b(?P<kind>FY|(?:1[0-2]|[1-9])M)(?P<year>{_YEAR})\b', re.I)
_DATE = rf'(?:{_END},? {_YEAR}|{_YEAR}-\d{{2}}-\d{{2}})'
_DATED_COMPARISON = re.compile(rf'\bfrom (?P<start>{_DATE}) to (?P<end>{_DATE})(?![\w-])', re.I)


def _period_kind(heading):
    duration = heading['duration']
    if duration is None:
        return 'as_of'
    return 'FY' if duration.lower().startswith('year') else f'{month_count(duration.lower().split()[0])}M'


def _header_windows(header, year_line, periods):
    """Read fixed-layout heading fragments above each verified group of years."""
    years = list(re.finditer(_YEAR, year_line))
    labels = [label for label, _ in groupby(p for p in periods if p)]
    if len(years) != len(labels):
        return set()
    groups = []
    for index, (label, year) in enumerate(zip(labels, years)):
        owner = re.fullmatch(r'(FY|(?:1[0-2]|[1-9])M)(' + _YEAR + ')', label)
        dates = literal_calendar_dates(label)
        if owner and owner[2] == year[0]:
            kind = owner[1]
        elif len(dates) == 1 and next(iter(dates))[:4] == year[0]:
            kind = 'as_of'
        else:
            return set()
        # Consecutive as-of columns can have different month/day headings.
        # The printed geometry must independently agree with every stored date.
        key = kind, next(iter(dates))[5:] if kind == 'as_of' else None
        if not groups or groups[-1][0] != key:
            groups.append((key, [], []))
        groups[-1][1].append(index)
    centers = [(years[cols[0]].start() + years[cols[-1]].end()) / 2 for _, cols, _ in groups]
    for line in header:
        for span in re.finditer(r'\S+(?: \S+)*', line):
            if span[0].lower() in {'note', 'notes'} and span.end() <= years[0].start():
                continue
            center = (span.start() + span.end()) / 2
            distances = [abs(center - x) for x in centers]
            if distances.count(min(distances)) != 1:
                return set()
            groups[distances.index(min(distances))][2].append(span[0])
    windows = set()
    for (label, _), cols, fragments in groups:
        heading = re.fullmatch(r'(?:for (?:the )?)?' + _HEADING + ',?', ' '.join(fragments), re.I)
        if not heading:
            return set()
        prefix = _period_kind(heading)
        if prefix != label:
            return set()
        for col in cols:
            dates = literal_calendar_dates(f"{heading['end']} {years[col][0]}")
            if len(dates) != 1 or (prefix == 'as_of' and dates != literal_calendar_dates(labels[col])):
                return set()
            windows.add((prefix, dates.pop()))
    return windows


def _separate_annual_header(header, year_line, following, raw, periods):
    # Some tables begin their stored header at the years, with the annual
    # caption immediately above on the PDF. Require both adjacent raw tiers
    # below the caption and the same ordered years in the stored columns.
    if len(header) != 1 or not following:
        return set()
    caption = ' '.join(header[0].split())
    heading = re.fullmatch(_HEADING + ',?', caption, re.I)
    if not heading or _period_kind(heading) != 'FY':
        return set()
    key = [''.join(s.split()).casefold() for s in (year_line, following)]
    if raw[:2] != key:
        return set()
    years = re.findall(_YEAR, year_line)
    labels = [label for label, _ in groupby(p for p in periods if p)]
    if len(labels) != len(years) or any(label not in (year, 'FY' + year) for label, year in zip(labels, years)):
        return set()
    return _header_windows(header, year_line, ['FY' + year for year in years])


def cited_table_windows(quotes, pages):
    """Collect only windows with both cited header tiers and matching stored columns."""
    windows = set()
    for number in {q.page for q in quotes}:
        if not (1 <= number <= len(pages) and pages[number - 1].page_number == number):
            continue
        page = pages[number - 1]
        blocks = [[' '.join(line.split()) for line in q.text.splitlines() if line.strip()]
                  for q in quotes if q.page == number]
        cited_lines = {line for block in blocks for line in block}
        if not any(_YEAR_ROW.fullmatch(line) for line in cited_lines):
            continue
        lines = [line for line in page.text.splitlines() if line.strip()]
        for i, line in enumerate(lines):
            if not _YEAR_ROW.fullmatch(line) or ' '.join(line.split()) not in cited_lines:
                continue
            for start in range(max(0, i - 5), i):
                header = lines[start:i]
                tier = [' '.join(s.split()) for s in header]
                if not any(block[n:n+len(tier)] == tier for block in blocks
                           for n in range(len(block)-len(tier)+1)):
                    continue
                # Match complete physical header lines in one table. Preserve column geometry
                # from the original page because quote normalization loses its leading spaces.
                key = [''.join(s.split()).casefold() for s in [*header, line]]
                candidates = []
                for table in page.tables:
                    raw = [''.join(s.split()).casefold() for s in table.raw_header_lines]
                    if any(raw[n:n+len(key)] == key for n in range(len(raw)-len(key)+1)):
                        candidates.append(_header_windows(header, line, table.column_periods))
                    elif i + 1 < len(lines):
                        separate = _separate_annual_header(header, line, lines[i + 1], raw, table.column_periods)
                        if separate:
                            candidates.append(separate)
                if candidates and all(candidate == candidates[0] for candidate in candidates):
                    windows.update(candidates[0])
    return windows


def mask_cited_table_windows(text, quotes, pages):
    """Mask only complete periods for which the driver cites both adjacent header tiers."""
    if not pages or not (_WINDOW.search(text) or _DATED_COMPARISON.search(text) or _COMPACT_WINDOW.search(text)):
        return text
    windows = cited_table_windows(quotes, pages)
    def mask(match):
        prefix = _period_kind(match)
        years = [match['year'], *re.findall(_YEAR, match['more'] or '')]
        for year in years:
            dates = literal_calendar_dates(f"{match['end']} {year}")
            if not any((prefix, date) in windows for date in dates):
                return match[0]
        return ' '
    def mask_balance_comparison(match):
        for endpoint in ('start', 'end'):
            dates = literal_calendar_dates(match[endpoint])
            if len(dates) != 1 or ('as_of', dates.pop()) not in windows:
                return match[0]
        return ' '
    def mask_compact_window(match):
        ends = {date for kind, date in windows
                if kind == match['kind'].upper() and date[:4] == match['year']}
        return ' ' if len(ends) == 1 else match[0]

    return _COMPACT_WINDOW.sub(mask_compact_window,
        _DATED_COMPARISON.sub(mask_balance_comparison, _WINDOW.sub(mask, text)))
