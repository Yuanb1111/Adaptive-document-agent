"""Verify named reporting windows against the cited physical table header and year row."""
import re
from itertools import groupby

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
from adaptive_document_agent.services.calendar_claims import literal_calendar_dates


_YEAR = r'(?:19|20)\d{2}'
_YEAR_ROW = re.compile(rf'\s*{_YEAR}(?:\s+{_YEAR})+\s*')
_DURATION = r'(?:years?|(?:' + '|'.join(MONTH_COUNTS) + r'|1[0-2]|[1-9]) months?)'
_HEADING = rf'(?P<duration>{_DURATION}) ended (?P<end>[A-Za-z]+ \d{{1,2}})'
_YEAR_LIST = rf'(?P<more>(?:\s*(?:,\s*(?:and\s+)?|\band\s+){_YEAR}\b)+)(?=\s*(?:[;:.)]|$))'
_WINDOW = re.compile(rf'\b{_HEADING},? (?P<year>{_YEAR})\b(?:{_YEAR_LIST})?', re.I)


def _header_windows(header, year_line, periods):
    """Read fixed-layout heading fragments above each verified group of years."""
    years = list(re.finditer(_YEAR, year_line))
    labels = [label for label, _ in groupby(p for p in periods if p)]
    if len(years) != len(labels):
        return set()
    groups = []
    for index, (label, year) in enumerate(zip(labels, years)):
        owner = re.fullmatch(r'(FY|(?:1[0-2]|[1-9])M)(' + _YEAR + ')', label)
        if not owner or owner[2] != year[0]:
            return set()
        if not groups or groups[-1][0] != owner[1]:
            groups.append((owner[1], [], []))
        groups[-1][1].append(index)
    centers = [(years[cols[0]].start() + years[cols[-1]].end()) / 2 for _, cols, _ in groups]
    for line in header:
        for span in re.finditer(r'\S+(?: \S+)*', line):
            center = (span.start() + span.end()) / 2
            distances = [abs(center - x) for x in centers]
            if distances.count(min(distances)) != 1:
                return set()
            groups[distances.index(min(distances))][2].append(span[0])
    windows = set()
    for label, cols, fragments in groups:
        heading = re.fullmatch(r'(?:for (?:the )?)?' + _HEADING + ',?', ' '.join(fragments), re.I)
        if not heading:
            return set()
        duration = heading['duration'].lower()
        prefix = 'FY' if duration.startswith('year') else f'{month_count(duration.split()[0])}M'
        if prefix != label:
            return set()
        for col in cols:
            dates = literal_calendar_dates(f"{heading['end']}, {years[col][0]}")
            if len(dates) != 1:
                return set()
            windows.add((prefix, dates.pop()))
    return windows


def mask_cited_table_windows(text, quotes, pages):
    """Mask only complete periods for which the driver cites both adjacent header tiers."""
    if not pages or not _WINDOW.search(text):
        return text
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
                if candidates and all(candidate == candidates[0] for candidate in candidates):
                    windows.update(candidates[0])
    def mask(match):
        period = match['duration'].lower()
        prefix = 'FY' if period.startswith('year') else f'{month_count(period.split()[0])}M'
        years = [match['year'], *re.findall(_YEAR, match['more'] or '')]
        for year in years:
            dates = literal_calendar_dates(f"{match['end']}, {year}")
            if not any((prefix, date) in windows for date in dates):
                return match[0]
        return ' '
    return _WINDOW.sub(mask, text)
