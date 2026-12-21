"""Check explicit percentage lists against one named, period-labelled source row."""

from dataclasses import dataclass
import re

from adaptive_document_agent.extraction.period_header_geometry import MONTH_DURATION, month_count

_PERCENT = re.compile(r'(?<![\d.])[+−-]?\d+(?:,\d{3})*(?:\.\d+)?\s*[%％]')
_JOIN = re.compile(r'\s*(?:,?\s*and|[,，、及和])\s*', re.I)
_PERIOD = re.compile(r'(?<![\d.,])(?:(FY|1[0-2]M|[1-9]M)\s*)?((?:19|20)\d{2})(?!\d|[,.]\d)', re.I)


@dataclass(frozen=True)
class PercentageRow:
    label: str
    page: int
    periods: tuple[str, ...]
    values: tuple[str, ...]


def _stated_periods(text):
    """Keep annual and interim occurrences of the same year distinct."""
    periods = []
    for clause in re.split(r'[;；。]|\.(?=\s|$)', text):
        start, duration = 0, ''
        for match in _PERIOD.finditer(clause):
            prefix = clause[start:match.start()]
            count = re.search(MONTH_DURATION, prefix, re.I)
            if count:
                duration = f'{month_count(count[1])}M'
            elif re.search(r'\byears?\s+ended\b', prefix, re.I):
                duration = 'FY'
            periods.append(((match[1] or duration).upper(), match[2]))
            start = match.end()
    return periods


def percentage_row_errors(text: str, rows: set[PercentageRow]) -> list[str]:
    """Validate direct row restatements only, never supply new numeric support."""
    if not rows:
        return []
    errors = []
    for sentence in re.split(r'。|\.(?=\s|$)', text):
        points = list(_PERCENT.finditer(sentence))
        if not points or not all(_JOIN.fullmatch(sentence[a.end():b.start()])
                                 for a, b in zip(points, points[1:])):
            continue
        prefix = sentence[:points[0].start()]
        matches = [row for row in rows if re.search(
            r'(?<!\w)' + re.escape(row.label) + r'(?!\w)', prefix, re.I)]
        if len(matches) != 1:
            continue
        row = matches[0]
        values = tuple(format(float(m[0].replace('−', '-').replace(',', '').rstrip('%％')), '.15g')
                       for m in points)
        expected = None
        dates = _stated_periods(sentence)
        ordered = re.search(r'\brespectively\b|分别|分別', sentence, re.I)
        if ordered and not dates:
            dates = _stated_periods(text)
        if len(dates) == len(values) and (ordered or len(values) == 1):
            expected = [''] * len(values)
            # A year can occur both annually and as an interim. Reserve the
            # explicitly qualified columns before matching bare years one-to-one.
            available = dict(zip(row.periods, row.values))
            for i, (basis, year) in sorted(enumerate(dates), key=lambda item: not item[1][0]):
                candidates = [p for p in available if p == basis + year or (not basis and p.endswith(year))]
                if len(candidates) != 1:
                    return [f'page {row.page}, row {row.label}: percentage period {basis}{year} '
                            f'is missing or ambiguous in {row.periods}']
                expected[i] = available.pop(candidates[0])
        elif ordered and len(values) == len(row.values) and not dates:
            expected = row.values
        if (not set(values).issubset(row.values)
                or (expected is not None and tuple(expected) != values)):
            errors.append(f'page {row.page}, row {row.label}: percentage values {values} '
                          f'do not match the source periods {list(zip(row.periods, row.values))}')
    return errors
