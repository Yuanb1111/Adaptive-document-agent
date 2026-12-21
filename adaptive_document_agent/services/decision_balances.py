"""Index dated amounts before writing and keep them separate from annual columns."""
from collections import defaultdict
from datetime import date

from .decision_evidence import _cell_matches
from .decision_assurance import column_status, date_headers


def _basis(o):
    return o.entity,o.currency,o.unit_scale,o.dimensions.get('column_role')


def dated_pair(series):
    """Use only two real, independently bound dates. Never project a fiscal year end."""
    obs = series.observations[-2:]
    if len(obs)!=2:
        return None
    for o in obs:
        if (o.unit!='currency' or not o.currency or not o.as_of_date or o.as_of_date!=o.period
                or o.period_type not in ('point_in_time','balance_sheet_date')
                or _basis(o)!=_basis(obs[0]) or o.raw_unit!=obs[0].raw_unit
                or not _cell_matches(o,series.table)):
            return None
        try:
            if date.fromisoformat(o.period).isoformat()!=o.period:
                return None
        except ValueError:
            return None
    return series.periods[-2:] if obs[0].period<obs[1].period else None


def balance_windows(rows):
    """Present all comparable pairs for materiality review. The model selects the rows."""
    windows = defaultdict(list)
    for key,s in rows.items():
        dates = dated_pair(s)
        if dates:
            current = s.observations[-1]
            windows[(dates,current.entity,s.unit)].append(dict(
                series=key,source_row=s.source_label,context=current.dimensions.get('table_context'),
                pdf=s.pages,amounts=[o.raw_value for o in s.observations[-2:]],
                change=s.change,assurance=[column_status(s,j) for j in (-2,-1)]))
    return [dict(dates=list(dates),entity=entity,unit=unit,rows=items)
            for (dates,entity,unit),items in sorted(windows.items(),key=lambda p:p[0][0][::-1],reverse=True)]


def balance_context(focus,rows):
    """The writer receives the source pages of each chosen point-in-time comparison."""
    chosen = {k for item in focus.disclosures for k in getattr(item,'series',())}
    return {p for k in chosen if k in rows and dated_pair(rows[k]) for p in rows[k].pages}


def balance_cells(series, dates):
    """Align two actual table columns, preserving explicit gaps without imputing a change."""
    from .decision_statements import _dash
    cells = []
    for day in dates:
        if day in series.periods:
            index = series.periods.index(day)
            o = series.observations[index]
            cells.append(dict(period=day, raw=o.raw_value, observation=o.id,
                              status=column_status(series,index)))
        else:
            proof = _dash(series,day)
            statuses = getattr(series.table,'column_audit_statuses',())
            if proof['column'] >= len(statuses):
                raise ValueError('Missing audit basis for a printed balance gap.')
            cells.append(dict(period=day, raw=proof['raw'], observation=None,
                              status=statuses[proof['column']] or 'unknown', proof=proof))
    if not any(c['observation'] for c in cells):
        raise ValueError('A balance row must show a real observation.')
    return cells


def balance_window(series):
    """Only a complete row can establish the displayed window and audit qualifications."""
    dates = max(s.periods[-2:] for s in series)
    full = [s for s in series if s.periods[-2:]==dates]
    for s in series:
        if s.periods[-2:] == dates:
            continue
        if (s.periods[-1] > dates[-1] or any(d>dates[0] and d not in dates for d in s.periods)
                or not any(s.table.table_id==other.table.table_id for other in full)):
            raise ValueError('Balances require the same two reporting dates.')
        cells = balance_cells(s, dates)
        if any(cell['status']!=column_status(full[0],i) for cell,i in zip(cells,(-2,-1))):
            raise ValueError('Inconsistent audit qualifications across balance columns.')
    return dates,full


def split_rows(exhibit,rows):
    """Check two distinct, ordered sections. Never align a flow with a balance."""
    annual,balances = [],[]
    years,basis = None,None
    for measure in exhibit.measures:
        series = rows[measure.series]
        current = series.observations[-1]
        if basis is None:
            basis = _basis(current)
        if _basis(current)!=basis or current.unit!='currency' or not current.currency:
            raise ValueError('Different reporting entities, currencies or scales.')
        pair = dated_pair(series)
        if pair:
            balances.append(measure)
        else:
            if (exhibit.layout!='annual_and_balances' or balances or len(series.periods)!=3
                    or (years and years!=series.periods)
                    or any(o.as_of_date or o.period_type!='fiscal_year' or o.unit!='currency'
                           or _basis(o)!=basis or not _cell_matches(o,series.table)
                           for o in series.observations)):
                raise ValueError('Use a matched three-year section followed by explicit balance dates.')
            annual.append(measure)
            years = series.periods
    if len(balances)<2 or (exhibit.layout=='annual_and_balances' and not annual):
        raise ValueError('Missing annual rows or a pair of balance measures.')
    balance_window([rows[m.series] for m in balances])
    return annual,balances


def balance_grid(exhibit,rows,chinese):
    annual,balances = split_rows(exhibit,rows)
    matrix = []
    unit = '单位' if chinese else 'Unit'
    if annual:
        matrix.append(['年度数据' if chinese else 'Annual figures',unit,*rows[annual[0].series].periods])
        for m in annual:
            s = rows[m.series]
            matrix.append([m.label,s.unit,*[o.raw_value for o in s.observations]])
    dates,full = balance_window([rows[m.series] for m in balances])
    headings = date_headers(full,chinese)
    matrix.append(['期末余额' if chinese else 'Balances at date',unit,
                   *headings,'变动额' if chinese else 'Change'])
    for m in balances:
        s = rows[m.series]
        cells = balance_cells(s,dates)
        change = s.change if all(c['observation'] for c in cells) else ('不适用' if chinese else 'N/A')
        matrix.append([m.label,s.unit,*[c['raw'] for c in cells],change])
    return matrix
