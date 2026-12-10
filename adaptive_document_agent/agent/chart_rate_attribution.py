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


def corroborated_chart_rate(message, drivers, observations, result, *, proofs=None):
    """Add source attribution only where both annual balances, dates, measure and rate agree."""
    if 'Calculated CAGR for ' not in message or not drivers:
        return message
    pages = {p.page_number: p for p in result.document.pages}
    by_id = {o.id: o for o in observations}
    dates = {}
    charts = {frozenset(chart.observation_ids) for chart in result.charts}
    candidates = [c for c in calculation_catalog(observations).values() if c['kind'] == 'cagr'
                  and frozenset(c['observation_ids']) in charts
                  and all(re.fullmatch(r'FY\d{4}', period or '') for period in c['periods'])]
    for calc in candidates:
        metric, rate = calc['metric'], calc['display']
        caption = f"Calculated CAGR for {metric} was {rate} from {calc['periods'][0]} to {calc['periods'][-1]}."
        if (message.count(caption) != 1 or not (message.startswith(caption) or '. ' + caption in message)
                or sum(c['metric'] == metric and c['periods'] == calc['periods'] for c in candidates) != 1):
            continue
        start, end = (by_id[calc['observation_ids'][i]] for i in (0, -1))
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
