"""Corroborate a calculated annual rate with a separately cited, literal disclosure."""
from decimal import Decimal
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from adaptive_document_agent.services.presentation_evidence import calculation_catalog
from adaptive_document_agent.validation.flow_date_notation import _column_closing


_SCALES = {'thousand': 1000, 'million': 1000000, 'billion': 1000000000}


def _endpoint(name):
    return (rf'(?P<{name}_currency>[A-Z]{{3}})\s*(?P<{name}_amount>\d[\d,]*(?:\.\d+)?) '
            rf'(?P<{name}_scale>thousand|million|billion) for the year ended '
            rf'(?P<{name}_date>[A-Za-z]+ \d{{1,2}},? (?:19|20)\d{{2}})')


def _matches_endpoint(match, name, obs, closing):
    if (obs.currency != match[name + '_currency'] or obs.unit != 'currency'
            or literal_calendar_dates(match[name + '_date']) != {closing}):
        return False
    literal = Decimal(match[name + '_amount'].replace(',', ''))
    level = Decimal(str(obs.value)) / _SCALES[match[name + '_scale'].lower()]
    return abs(level - literal) < Decimal(1).scaleb(literal.as_tuple().exponent) / 2


def _reported_chart_cell(calc, rows, result):
    periods, metric = calc['periods'], calc['metric']
    if not all(re.fullmatch(r'(?:19|20)\d{2}', p or '') for p in periods):
        return None
    tables = {rows[k].table_id for k in calc['observation_ids']}
    if len(tables) != 1 or None in tables:
        return None
    table = tables.pop()
    period = periods[0] + '–' + periods[-1]
    header = re.compile(r'CAGR\s+' + periods[0] + r'\s*[-–—]\s*' + periods[-1], re.I)
    cells = [(o, e) for o in result.observations if o.period == period and o.table_id == table
             and o.dimensions.get('chart_reported_cagr') == metric and o.unit == 'percent' and not o.anomaly_notes
             for e in o.evidence if e.extraction_method == 'digital_chart_cell' and e.bbox
             and e.row_label == metric and e.table_id == table and e.text == o.raw_value
             and header.fullmatch(e.column_label or '') and e.page in calc['source_pages']]
    if len(cells) == 1:
        cell, source = cells[0]
        return dict(source_page=source.page, source_header=source.column_label, reported_observation_id=cell.id,
                    source_bbox=source.bbox, normalized_source_excerpt=source.text, reported_rate=cell.raw_value)
    return None


def corroborated_chart_rate(message, drivers, observations, result, *, proofs=None):
    """Add source attribution only where both annual balances, dates, measure and rate agree."""
    if 'Calculated CAGR for ' not in message:
        return message
    pages = {p.page_number: p for p in result.document.pages}
    by_id = {o.id: o for o in observations}
    dates = {}
    charts = {frozenset(chart.observation_ids) for chart in result.charts}
    candidates = [c for c in calculation_catalog(observations).values() if c['kind'] == 'cagr'
                  and frozenset(c['observation_ids']) in charts]
    for calc in candidates:
        metric, rate = calc['metric'], calc['display']
        caption = f"Calculated CAGR for {metric} was {rate} from {calc['periods'][0]} to {calc['periods'][-1]}."
        if (message.count(caption) != 1 or not (message.startswith(caption) or '. ' + caption in message)
                or sum(c['metric'] == metric and c['periods'] == calc['periods'] for c in candidates) != 1):
            continue
        start, end = (by_id[calc['observation_ids'][i]] for i in (0, -1))
        if not all(re.fullmatch(r'FY\d{4}', period or '') for period in calc['periods']):
            evidence = _reported_chart_cell(calc, by_id, result)
            if evidence:
                window = f"from {calc['periods'][0]} to {calc['periods'][-1]}"
                companion = by_id.get(evidence['reported_observation_id'])
                if not (companion and f'Reported {companion.metric_original} — {companion.period}: {companion.raw_value}.' in message):
                    copy = (f"The source chart reports a CAGR of {evidence['reported_rate']} for {metric} {window}. "
                            f"The CAGR recalculated from the plotted amounts was {rate} {window}.")
                    message = message.replace(caption, copy)
                if proofs is not None:
                    proofs.append(dict(**evidence, calculation_id=calc['id'], metric=metric,
                                       endpoint_observations=[start.id, end.id], calculated_value=calc['value']))
            continue
        first, last = (_column_closing(o, 'FY', o.period[2:], pages, dates) for o in (start, end))
        if not first or not last:
            continue
        pattern = re.compile(r'(?:\bincrease in |\bdecrease in |\bour |(?:^|[.!?]\s+))'
            + re.escape(metric) + r'(?:, which)? (?:grew|increased|declined|decreased) at a CAGR of '
            + re.escape(rate) + r' from ' + _endpoint('start') + ' to ' + _endpoint('end') + r'(?=\.(?:\s|$))', re.I)
        matches = set()
        for driver in drivers:
            if driver.scope.casefold() != metric.casefold() or 'cagr' not in driver.description.casefold():
                continue
            for q in driver.proof_quotes:
                if q.page not in pages or q.text not in pages[q.page].text:
                    continue
                for match in pattern.finditer(' '.join(q.text.split())):
                    if (_matches_endpoint(match, 'start', start, first)
                            and _matches_endpoint(match, 'end', end, last)):
                        matches.add((q.page, match['start_date'], match['end_date'], match[0].strip()))
        if len(matches) == 1:
            page, first_date, last_date, excerpt = matches.pop()
            period = f'from the year ended {first_date} to the year ended {last_date}'
            copy = (f'The filing reports a CAGR of {rate} for {metric} {period}. '
                    f'The CAGR recalculated from the chart amounts was also {rate} {period}.')
            message = message.replace(caption, copy)
            if proofs is not None:
                proofs.append(dict(calculation_id=calc['id'], metric=metric, reported_rate=rate,
                    normalized_source_excerpt=excerpt, source_page=page, endpoint_observations=[start.id, end.id],
                    calculated_value=calc['value'], start_date=first, end_date=last))
    return message
