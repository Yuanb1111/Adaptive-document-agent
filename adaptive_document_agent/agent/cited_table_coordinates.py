"""Resolve literal row labels and multi-line dates within a cited source table."""
from datetime import date
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates


def _lines(text):
    return [' '.join(line.split()) for line in text.splitlines() if line.strip()]


def _row_quoted(row, lines):
    if row.alignment_status != 'resolved' or not row.cells or not row.cells[0]:
        return False
    values = ' '.join(value for value in row.cells[1:] if value)
    if not values or not re.search(r'\d', values):
        return False
    pattern = re.escape(row.cells[0]) + r'[. …·]+' + re.escape(values)
    return any(re.fullmatch(pattern, line) for line in lines)


def cited_row_label(label, quotes, pages):
    """A direction noun in a printed row name cannot license a prose prediction."""
    for quote in quotes:
        page = next((p for p in pages if p.page_number == quote.page), None)
        if not page:
            continue
        lines = set(_lines(quote.text)) & set(_lines(page.text))
        if any(row.cells and row.cells[0] == label and _row_quoted(row, lines)
               for table in page.tables for row in table.rows):
            return True
    return False


def _snapshot_columns(header, table):
    years = header[-1].split()
    periods = [p for p in table.column_periods if p]
    if len(periods) != len(years) or len(set(periods)) != len(years):
        return set()
    try:
        dates = [date.fromisoformat(p) for p in periods]
    except ValueError:
        return set()
    if [str(day.year) for day in dates] != years:
        return set()
    # Require every month/day to occur explicitly and in column order.
    printed = [re.sub(r'^as (?:of|at)\s*', '', line, flags=re.I).rstrip(',') for line in header[:-1]]
    printed = [line for line in printed if line]
    from itertools import groupby
    groups = [next(values) for _, values in groupby(dates, key=lambda d: (d.month, d.day))]
    if len(printed) != len(groups):
        return set()
    for label, first in zip(printed, groups, strict=True):
        if literal_calendar_dates(label + ' ' + str(first.year)) != {first.isoformat()}:
            return set()
    return set(periods)


def _header_dates(quote, quotes, pages):
    header = _lines(quote.text)
    if (len(header) < 2 or not re.match(r'^as (?:of|at)\b', header[0], re.I)
            or not re.fullmatch(r'(?:19|20)\d{2}(?: (?:19|20)\d{2})+', header[-1])):
        return None
    page = next((p for p in pages if p.page_number == quote.page), None)
    if not page:
        return set()
    original = _lines(page.text)
    if sum(original[i:i+len(header)] == header for i in range(len(original))) != 1:
        return set()
    lines = {line for q in quotes if q.page == quote.page for line in _lines(q.text)} & set(original)
    candidates = []
    for table in page.tables:
        raw = [' '.join(s.split()) for s in table.raw_header_lines]
        if (any(raw[i:i+len(header)] == header for i in range(len(raw)))
                and any(_row_quoted(row, lines) for row in table.rows)):
            candidates.append(_snapshot_columns(header, table))
    return candidates[0] if len(candidates) == 1 else set()


def context_calendar_dates(page, source_pages, allowed=None):
    """Never join the last month/day on a tiered header to its first year."""
    dates = set()
    for quote in page.all_context_evidence:
        if allowed is not None and quote.page not in allowed:
            continue
        owners = [item.proof_quotes for item in page.source_context if quote in item.proof_quotes]
        bound = [_header_dates(quote, proofs, source_pages) for proofs in owners or [[quote]]]
        if bound[0] is None:
            dates.update(literal_calendar_dates(quote.text))
        else:
            dates.update(set.intersection(*bound))
    return dates
