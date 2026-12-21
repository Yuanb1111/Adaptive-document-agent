"""Align reported statement columns without synthesizing observations for printed dashes."""
from .financial_formatter import normalize_currency_symbol


def _identity(o):
    return o.entity,o.unit,o.currency,o.unit_scale,o.period_type,o.period_basis,o.dimensions.get('column_role')


def _dash(series,period):
    first = series.observations[0]
    table = series.table
    if table is None or table.table_id!=first.table_id or table.column_periods.count(period)!=1:
        raise ValueError('Missing or ambiguous statement column.')
    row = table.rows[first.row_id]
    j = table.column_periods.index(period)
    if (not j or row.alignment_status!='resolved' or row.page not in series.pages
            or j>=min(len(row.cells),len(table.headers),len(table.column_types),
                      len(table.column_currencies),len(table.column_scales))
            or table.column_types[j]!=first.dimensions.get('column_role')
            or normalize_currency_symbol(table.column_currencies[j])!=normalize_currency_symbol(first.currency)
            or table.column_scales[j]!=first.unit_scale
            or row.cells[j] not in ('–','—','-')):
        raise ValueError('A missing observation needs an explicit dash in the matching source column.')
    return dict(raw=row.cells[j],column=j,header=table.headers[j],page=row.page,
                table=table.table_id,row=first.row_id,period=period)


def statement(exhibit,rows):
    """At least one selected row must establish the complete ordered period window."""
    if exhibit.reconciliation:
        from .decision_reconciliation import reconcile
        return reconcile(exhibit,rows)
    series = [rows[m.series] for m in exhibit.measures]
    full = max(series,key=lambda s:len(s.periods))
    periods = full.periods
    first = full.observations[0]
    if (first.unit!='currency' or not first.currency or len(periods)>5
            or any(_identity(o)!=_identity(first) for s in series for o in s.observations)):
        raise ValueError('Statement rows require compatible entity, reporting basis, currency and scale.')
    result = [aligned_row(s,periods,m.label) for m,s in zip(exhibit.measures,series,strict=True)]
    return dict(periods=list(periods),rows=result)


def aligned_row(series,periods,label):
    if tuple(p for p in periods if p in series.periods)!=series.periods:
        raise ValueError('Statement periods are not a subset of the selected window.')
    cells = {o.period:o for o in series.observations}
    values,dashes = [],[]
    for period in periods:
        if period in cells:
            values.append(cells[period].raw_value)
        else:
            proof = _dash(series,period)
            values.append(proof['raw'])
            dashes.append(proof)
    return dict(series=series.key,label=label,unit=series.unit,values=values,dashes=dashes)


def statement_evidence(draft,rows):
    return {str(i):statement(e,rows) for i,e in enumerate(draft.exhibits,1) if e.layout=='statement'}
