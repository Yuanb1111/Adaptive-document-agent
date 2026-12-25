"""Bind explicit audit qualifications to the dates they actually cover."""
from datetime import date
import re


_LABELS = {
    'audited': ('audited','已审计'),
    'unaudited': ('unaudited','未经审计'),
}


def column_status(series, index):
    observation = series.observations[index]
    status = observation.audited_status or 'unknown'
    columns = getattr(series.table,'column_audit_statuses',None)
    j = observation.column_id
    if columns:
        if not j or j>=len(columns):
            raise ValueError('Missing source column for audit qualification.')
        explicit = columns[j] or 'unknown'
        if explicit!='unknown':
            if status not in ('unknown',explicit):
                raise ValueError('Observation and source column disagree on audit status.')
            status = explicit
    if status!='unknown' and status not in _LABELS:
        raise ValueError('Unsupported source audit qualification.')
    return status


def date_headers(series, chinese):
    """A column-level qualification must be true for every row under the date."""
    headers = []
    for index in (-2,-1):
        periods = {s.periods[index] for s in series}
        statuses = {column_status(s,index) for s in series}
        if len(periods)!=1 or len(statuses)!=1:
            raise ValueError('Separate rows with different dates or audit qualifications.')
        period,status = periods.pop(),statuses.pop()
        if status!='unknown':
            label = _LABELS[status][int(chinese)]
            period += f'（{label}）' if chinese else f' ({label})'
        headers.append(period)
    return headers


def common_qualifications(exhibit, rows, chinese):
    """List only explicit, unanimous column qualifications in the visible window."""
    if exhibit.layout not in ('table','paired_table','charts','chart_table','matrix'):
        return []
    selected = [rows[m.series] for m in exhibit.measures]
    if not selected or any(s.periods != selected[0].periods for s in selected[1:]):
        return []
    labels = []
    for i,period in enumerate(selected[0].periods):
        statuses = {column_status(s,i) for s in selected}
        if len(statuses) == 1 and 'unknown' not in statuses:
            label = _LABELS[statuses.pop()][int(chinese)]
            labels.append(f'{period}（{label}）' if chinese else f'{period} ({label})')
    return labels


_UNAUDITED = re.compile(r'\bunaudited\b|未(?:经|經)?(?:审计|審計|審核|审核)', re.I)


def _qualified(point, cells, day, observation):
    """A trailing label on a single amount cannot qualify later balances."""
    if not _UNAUDITED.search(point.heading + ' ' + point.text):
        return False
    # Reference expansions are in reading order. A heading or a leading
    # qualification can govern the whole dated list, including detached quotes.
    amounts = []
    cursor = 0
    applicable = False
    start = 0
    stop = len(point.text)
    for cell in cells:
        display = cell.get('display')
        if not display:
            continue
        pos = point.text.find(display, cursor)
        if pos < 0:
            return False
        if cell.get('calendar'):
            if applicable and amounts:
                stop = pos
                break
            applicable = tuple(cell['calendar']) in (
                (day.year, day.month, day.day), (day.year, day.month, None))
            if not applicable:
                start = pos + len(display)
        elif applicable or cell.get('observation') == observation:
            amounts.append((pos, pos + len(display)))
        cursor = pos + len(display)
    if len(amounts) < 2:
        return True
    if _UNAUDITED.search(point.heading) or _UNAUDITED.search(point.text[start:amounts[0][0]]):
        return True
    return all(_UNAUDITED.search(point.text[end:next_pos])
               for (_, end), (next_pos, _) in zip(amounts, [*amounts[1:], (stop, 0)]))


def check_dated_copy(draft,rows,bindings):
    """Check linked, explicitly dated balance quotations before review and publication."""
    from .decision_references import points
    from .decision_balances import split_rows, balance_window, balance_cells
    for key,point in points(draft):
        if not point.exhibit:
            continue
        exhibit = draft.exhibits[point.exhibit-1]
        if exhibit.layout not in ('balances','annual_and_balances'):
            continue
        _,balances = split_rows(exhibit,rows)
        window,_ = balance_window([rows[m.series] for m in balances])
        cells = bindings.get(key,{}).get('cells',[])
        dates = {tuple(cell['calendar']) for cell in cells if len(cell.get('calendar') or ())==3}
        observed = {c['observation'] for c in cells if c.get('observation')}
        for measure in balances:
            if point.supporting_series and measure.series not in point.supporting_series:
                continue
            s = rows[measure.series]
            for item in balance_cells(s,window):
                day = date.fromisoformat(item['period'])
                if ((day.year,day.month,day.day) not in dates and (day.year,day.month,None) not in dates
                        and item['observation'] not in observed):
                    continue
                if item['status']=='unaudited' and not _qualified(point,cells,day,item['observation']):
                    raise ValueError(f"Missing unaudited qualification for {item['period']} at {key}.")


def reviewed_headers(result,draft,rows):
    """Include the exact visible date headers in the final approval fingerprint."""
    from .decision_balances import split_rows, balance_window
    from .decision_render import _chinese
    headers = {}
    for i,exhibit in enumerate(draft.exhibits,1):
        if exhibit.layout in ('balances','annual_and_balances'):
            _,balances = split_rows(exhibit,rows)
            _,full = balance_window([rows[m.series] for m in balances])
            headers[str(i)] = date_headers(full,_chinese(result))
    return headers
