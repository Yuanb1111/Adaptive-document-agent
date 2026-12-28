"""Show a reviewer-identified closing series beside an inconsistent source explanation.

The observations keep their original fiscal-year keys. A display date requires
the printed header, the same ordered cells and an explicit closing row. The
reviewer identifies the comparison, Python binds and computes the two amounts.
"""
from datetime import date
from decimal import Decimal
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from adaptive_document_agent.services.presentation_evidence import calculation_catalog
from adaptive_document_agent.validation.presentation_numeric_evidence import _MONEY, _MONEY_SCALES, _currency
from .source_table_windows import _header_windows, _YEAR_ROW, cited_table_windows


def closing_dates(rows, pages):
    """Find one complete annual header on the physical page, including continuations."""
    if (len(rows) < 2 or len({(o.table_id, o.row_id, o.currency, o.unit_scale, o.entity) for o in rows}) != 1
            or any(not o.table_id or o.row_id is None or not o.column_id or o.validation_status != 'valid'
                   or not re.fullmatch(r'FY\d{4}', o.period or '') for o in rows)):
        return {}
    first = rows[0]
    tables = [t for page in pages for t in page.tables if t.table_id == first.table_id]
    if len(tables) != 1 or not 0 <= first.row_id < len(tables[0].rows):
        return {}
    table, = tables
    row = table.rows[first.row_id]
    page = next((p for p in pages if p.page_number == row.page), None)
    if not page or row.alignment_status != 'resolved' or not row.cells or not row.cells[0]:
        return {}
    ordered = sorted(rows, key=lambda o:o.column_id)
    columns = [i for i, period in enumerate(table.column_periods) if period]
    if [o.column_id for o in ordered] != columns:
        return {}
    for o in ordered:
        j = o.column_id
        if (j >= min(len(row.cells), len(table.headers)) or table.column_periods[j] != o.period
                or row.cells[j] != o.raw_value or not any(e.page == row.page and e.table_id == table.table_id
                    and e.row_label == row.cells[0] and e.column_label == table.headers[j]
                    and e.text == o.raw_value for e in o.evidence)):
            return {}
    # A year-ended heading also covers flows. Require a matching explicit
    # closing line on this same page before giving the series as-of labels.
    if not any(r.page == row.page and r.alignment_status == 'resolved'
               and len(r.cells) > max(columns)
               and re.search(r'\b(?:at (?:the )?end of (?:the )?year|closing balance)\b', r.cells[0] or '', re.I)
               and all(r.cells[j] == row.cells[j] for j in columns) for r in table.rows):
        return {}
    raw = [' '.join(line.split()) for line in table.raw_header_lines]
    lines = [line for line in page.text.splitlines() if line.strip()]
    candidates = []
    for header, years in zip(lines, lines[1:]):
        if not _YEAR_ROW.fullmatch(years):
            continue
        pair = [' '.join(s.split()) for s in (header, years)]
        if not any(raw[i:i+2] == pair for i in range(len(raw)-1)):
            continue
        windows = _header_windows([header], years, table.column_periods)
        if windows:
            candidates.append({'FY'+d[:4]:d for kind, d in windows if kind == 'FY'})
    if len(candidates) != 1 or set(candidates[0]) != {o.period for o in rows}:
        return {}
    dates = {o.id:candidates[0][o.period] for o in rows}
    if any(d and d != dates[o.id] for o in rows for d in (o.as_of_date, o.period_end)):
        return {}
    return dates


def _comparison(rows, dates, sentence):
    """Bind one cited increase to one same-currency, same-endpoint calculation."""
    endpoints = sorted(literal_calendar_dates(sentence))
    if len(endpoints) != 2 or not set(endpoints) <= set(dates.values()):
        return None
    amounts = [m for m in _MONEY.finditer(sentence) if m['currency']]
    if len(amounts) != 1:
        return None
    amount, = amounts
    scale = _MONEY_SCALES.get((amount['scale'] or '').lower())
    if (not scale or amount['accounting'] or amount['number'].startswith(('-', '−'))
            or not re.search(r'\b(?:increase of|increased by)\s*$', sentence[:amount.start()], re.I)):
        return None
    calculations = [c for c in calculation_catalog(rows).values()
                    if c['kind'] == 'yoy_absolute_change' and c['currency'] and c['value'] > 0
                    and _currency(c['currency']) == _currency(amount['currency'])
                    and [dates[i] for i in c['observation_ids']] == endpoints]
    if len(calculations) != 1:
        return None
    calculation, = calculations
    literal = Decimal(amount['number'].replace(',', ''))
    calculated = Decimal(str(calculation['value'])) / scale
    # A rounded prose amount is not an unexplained difference.
    if abs(calculated - literal) <= Decimal('0.5').scaleb(literal.as_tuple().exponent):
        return None
    unit = (' ' + amount['scale']) if amount['scale'] else ''
    value = f"{amount['currency']} {calculated.normalize():,f}{unit}"
    return calculation, value, amount[0].strip()


def _date(day):
    dt = date.fromisoformat(day)
    return f'{dt.day} {dt:%b %Y}'


def _flow_lists(text, drivers, result):
    """Restore a coordinated date list only from the driver's own annual columns."""
    for driver in drivers:
        if 'years ended' not in driver.description.lower():
            continue
        windows = cited_table_windows(driver.proof_quotes, result.document.pages)
        for kind, day in windows:
            if kind != 'FY' or day not in text:
                continue
            dt = date.fromisoformat(day)
            label = f'{dt:%B} {dt.day}, {dt.year}'
            if label in driver.description:
                text = text.replace(day, label)
    return text


def _series(chart, observations):
    by_id = {o.id:o for o in observations}
    return [by_id[k] for k in chart.observation_ids if k in by_id]


def same_chart_inputs(previous, current):
    """An independently checked brief may keep an otherwise identical exhibit.

    Revalidate closing labels against the source and the exact compiled page.
    This does not grant the changed chart a publication review.
    """
    if previous.charts == current.charts:
        return True
    if len(previous.charts) != len(current.charts):
        return False
    from .retained_page_sources import bound_authored_context
    bound = None
    for before, after in zip(previous.charts, current.charts, strict=True):
        if before == after:
            continue
        if before == after.model_copy(update={'y_axis_title': before.y_axis_title}):
            # The brief does not consume a web axis. An exact, reproducible
            # unit-only upgrade still invalidates the independent chart review.
            from .chart_planner import ChartPlanner
            rows = _series(before, current.observations)
            if (rows and rows == _series(before, previous.observations)
                    and ChartPlanner.refresh_period_labels(before, {o.id:o for o in rows}) == after):
                continue
            return False
        if (before.bound_closing_dates or before.closing_change_id or not after.bound_closing_dates
                or before != after.model_copy(
                    update={'bound_closing_dates': {}, 'closing_change_id': ''})):
            return False
        rows = _series(after, current.observations)
        if _display_dates(after, rows, current.document.pages) != after.bound_closing_dates:
            return False
        if bound is None:
            bound = bound_authored_context(current, current.presentation_plan)
        owners = [s for s in current.presentation_plan.slides if after.id in s.chart_ids]
        if (len(owners) != 1 or owners[0].id not in bound
                or after.closing_change_id and after.closing_change_id not in owners[0].calculation_ids):
            return False
    return True


def _display_dates(chart, rows, pages):
    from .table_balance_dates import table_dates
    return closing_dates(rows, pages) if chart.closing_change_id else table_dates(rows, pages)


def normalize_closing_interval(text, members, result):
    """Use a fiscal key for calculation checks only for its verified display date."""
    for chart in getattr(result, 'charts', ()):
        if not chart.bound_closing_dates:
            continue
        rows = _series(chart, members)
        if len(rows) != len(chart.observation_ids):
            continue
        dates = _display_dates(chart, rows, result.document.pages)
        if dates != chart.bound_closing_dates:
            continue
        ordered = sorted(rows, key=lambda o: dates[o.id])
        old = f'from {_date(dates[ordered[0].id])} to {_date(dates[ordered[-1].id])}'
        new = f'from {ordered[0].period} to {ordered[-1].period}'
        text = re.sub(re.escape(old) + r'(?![\w-])', new, text)
    return text


def bind_comparison(result, slide, rows, verdict):
    """A source review may request replacing a paraphrase by an existing quote."""
    note = verdict.source_note
    if (not note or not note.replaces or note.cells or verdict.accepted
            or len(slide.chart_ids) != 1 or note.replaces not in slide.bullets
            or not re.search(r'\bpoint[- ]in[- ]time\b', verdict.reason, re.I)
            or not re.search(r'\b(?:not reconcile|discrepancy|inconsistent)\b', verdict.reason, re.I)):
        return False
    chart = next((c for c in result.charts if c.id == slide.chart_ids[0]), None)
    if (not chart or chart.bound_closing_dates or chart.x_dimension or chart.series_dimension
            or chart.analysis_task_id or chart.total_observation_ids
            or chart.chart_type not in {'line','area','bar','horizontal_bar'}):
        return False
    members = _series(chart, rows)
    dates = closing_dates(members, result.document.pages)
    if not dates or set(chart.observation_ids) != dates.keys():
        return False
    check = _comparison(members, dates, note.sentence)
    if not check or check[2] not in verdict.reason:
        return False
    chart.bound_closing_dates = dates
    chart.closing_change_id = check[0]['id']
    if chart.closing_change_id not in slide.calculation_ids:
        slide.calculation_ids.append(chart.closing_change_id)
    return True


def project_comparison(result, rows, message, parts, drivers, notes):
    """Rebuild the visible correction on every rebind, never trust stored amounts."""
    from .review_source_notes import ReviewSourceNote
    charts = [c for c in result.charts if c.bound_closing_dates
              and set(c.observation_ids) == {o.id for o in rows}]
    if not charts:
        return message, parts
    chart, = charts
    if not chart.closing_change_id:
        from .table_balance_dates import dated_rate
        return dated_rate(message, chart, rows, result), parts
    if not notes:
        return message, parts
    dates = closing_dates(rows, result.document.pages)
    if dates != chart.bound_closing_dates:
        raise ValueError('Closing comparison lost its original header or cells')
    replacements = []
    for raw in notes:
        note = ReviewSourceNote.model_validate(raw)
        if not note.replaces or note.cells:
            continue
        check = _comparison(rows, dates, note.sentence)
        if check and check[0]['id'] == chart.closing_change_id:
            replacements.append((note, check))
    if len(replacements) != 1:
        raise ValueError('Closing comparison must retain one source statement and its calculated change')
    note, (calc, amount, quoted) = replacements[0]
    start, end = [_date(dates[key]) for key in calc['observation_ids']]
    label = next(e.row_label for e in rows[0].evidence if e.table_id == rows[0].table_id and e.row_label)
    summary = (f'The calculated change in {label} from {start} to {end} was {amount}. '
               f'This does not reconcile with the {quoted} cited in the following explanation.')
    quote = 'The source states, “' + ' '.join(note.sentence.split()) + '”'
    if parts.count(quote) != 1:
        raise ValueError('Closing comparison requires a separate, exact source statement')
    parts = [summary + ' ' + part if part == quote else _flow_lists(part, drivers, result) for part in parts]
    ordered = sorted(rows, key=lambda o: dates[o.id])
    old = f'from {ordered[0].period} to {ordered[-1].period}'
    new = f'from {_date(dates[ordered[0].id])} to {_date(dates[ordered[-1].id])}'
    return message.replace(old, new), parts
