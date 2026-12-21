"""Verify a model-selected signed reconciliation without synthesizing missing cells."""
from decimal import Decimal, ROUND_HALF_UP

from .decision_evidence import Series, source_amount, _cell_matches
from .decision_statements import _identity, aligned_row


def _trace(series, periods, label):
    first = series.observations[0]
    table = series.table
    if not table or any(o.table_id!=table.table_id or o.row_id!=first.row_id or not _cell_matches(o,table)
                        for o in series.observations):
        raise ValueError('Unverified reconciliation row.')
    record = aligned_row(series,periods,label)
    record.update(table=table.table_id,row=first.row_id,page=table.rows[first.row_id].page,
                  source_label=series.source_label,extracted_metric=first.metric_original,
                  observations=[o.id for o in series.observations])
    return record


def _additional(spec, selected, periods, first):
    # Only a sibling of a visible source row may supply a single observation.
    tables = {s.table.table_id:s for s in selected.values() if s.table}
    matches = [(s,o) for s in tables.values() for o in s.singletons if o.id==spec.observation]
    if len(matches)!=1:
        raise ValueError('Unknown or ambiguous additional observation.')
    sibling,obs = matches[0]
    if _identity(obs)!=_identity(first) or sibling.table.rows[obs.row_id].page not in sibling.pages:
        raise ValueError('Additional adjustment must match its source page and monetary basis.')
    row = _trace(Series(0,(obs,),sibling.table),periods,spec.label)
    row.pop('series')
    row['cell'] = obs.model_dump(mode='json')
    if obs.row_id>0:
        prior = sibling.table.rows[obs.row_id-1]
        if prior.page==row['page'] and prior.cells and not any(prior.cells[1:]):
            row['preceding_label'] = prior.cells[0]
    return row


def sparse_options(rows,context):
    """Offer only validated cells with explicit gaps in an available reporting window."""
    from adaptive_document_agent.models.decision import SparseAdjustment
    options = {}
    for k,series in rows.items():
        if not series.singletons or not set(series.pages)<=set(context):
            continue
        first = series.observations[0]
        for obs in series.singletons:
            key = (obs.id,series.periods)
            if key in options or obs.period not in series.periods or _identity(obs)!=_identity(first):
                continue
            try:
                spec = SparseAdjustment(observation=obs.id,label=obs.metric_original)
                row = _additional(spec,{k:series},series.periods,first)
            except ValueError:
                continue
            row.pop('cell')
            options[key] = dict(observation=obs.id,periods=series.periods,**row)
    return list(options.values())


def _verify_rate(amount, denominator, rate):
    if denominator==0 or (amount*100/denominator).quantize(
            Decimal(1).scaleb(rate.as_tuple().exponent),rounding=ROUND_HALF_UP)!=rate:
        raise ValueError('The reported percentage does not match the signed amount and denominator.')


def _published_rate_check(numerator, base, rates, rows):
    """Keep a source discrepancy visible only with a paired amount and explicit denominator."""
    differences, calculated = [], []
    for period,amount,denominator,rate in zip(base.periods,numerator.values,base.values,rates.values,strict=True):
        if not denominator:
            raise ValueError('Cannot verify a percentage against a zero denominator.')
        step = Decimal(1).scaleb(rate.as_tuple().exponent)
        actual = (amount*100/denominator).quantize(step,rounding=ROUND_HALF_UP)
        calculated.append(format(actual,'f'))
        if actual == rate:
            continue
        if (abs(rate-actual)>min(step,Decimal('0.1')) or actual*rate<=0 or
                rates.record()['column'].casefold() != ('% of '+base.source_label).casefold() or
                rates.source_label!=numerator.source_label):
            _verify_rate(amount,denominator,rate)
        differences.append(period)
    if not differences:
        return None
    # The same signed amount has to be printed next to the percentage
    # on the very same row, in the same table as the denominator.
    candidates = [s for s in rows.values() if s.periods==rates.periods and s.values==numerator.values
                  and s.source_label==rates.source_label
                  and all(a.table_id==r.table_id==b.table_id and a.row_id==r.row_id
                          and a.column_id==b.column_id and a.column_id+1==r.column_id
                          and _identity(a)==_identity(n) and _cell_matches(a,s.table)
                          for a,r,b,n in zip(s.observations,rates.observations,base.observations,
                                             numerator.observations,strict=True))]
    if len(candidates)!=1:
        raise ValueError('The reported percentage does not match the signed amount and denominator.')
    return dict(source_rate=rates.key, numerator=numerator.key, denominator=base.key,
                paired_amount=candidates[0].key, periods=differences, calculated=calculated)


def reconcile(exhibit, rows):
    spec = exhibit.reconciliation
    selected = {m.series:rows[m.series] for m in exhibit.measures}
    roles = [spec.reported,spec.adjusted,spec.denominator,spec.reported_rate,
             spec.adjusted_rate,*spec.adjustments]
    if (len(set(roles))!=len(roles) or not set(roles)<=selected.keys()
            or not (spec.adjustments or spec.additional)):
        raise ValueError('Select distinct visible series for each reconciliation role.')
    reference = selected[spec.reported]
    periods,first = reference.periods,reference.observations[0]
    if first.unit!='currency' or not first.currency or not 2<=len(periods)<=5:
        raise ValueError('A reconciliation requires a comparable monetary window.')
    visible, by_id = [],{}
    for m in exhibit.measures:
        s = selected[m.series]
        if m.series not in spec.adjustments and s.periods!=periods:
            raise ValueError('Incomplete reconciliation period window.')
        for o in s.observations:
            rate = o.unit=='percent'
            if ((m.series in roles and rate!=(m.series in (spec.reported_rate,spec.adjusted_rate)))
                    or (not rate and _identity(o)!=_identity(first))
                    or (rate and (o.unit_scale!=1 or o.currency or
                        (o.entity,o.period_type,o.period_basis)!=(first.entity,first.period_type,first.period_basis)))):
                raise ValueError('Incompatible reconciliation role, unit or scope.')
        by_id[m.series] = _trace(s,periods,m.label)
        visible.append(by_id[m.series])
    extras = [_additional(item,selected,periods,first) for item in spec.additional]
    pos = visible.index(by_id[spec.adjusted])
    visible[pos:pos] = extras
    coordinates = {(row['table'],row['row'],tuple(row['observations'])) for row in visible}
    if len(coordinates)!=len(visible) or len({row['label'].casefold() for row in visible})!=len(visible):
        raise ValueError('Duplicate reconciliation adjustment or display label.')
    changes = [by_id[k] for k in spec.adjustments]+extras
    for i,period in enumerate(periods):
        reported,adjusted,base,rate,adjusted_rate = (selected[k].values[i] for k in roles[:5])
        # Printed dashes are skipped. They stay dashes in the visible table and audit.
        terms = [source_amount(row['values'][i]) for row in changes
                 if not any(proof['period']==period for proof in row['dashes'])]
        if reported+sum(terms)!=adjusted:
            raise ValueError(f'Unreconciled signed adjustments in {period}.')
        _verify_rate(adjusted,base,adjusted_rate)
    difference = _published_rate_check(reference, selected[spec.denominator], selected[spec.reported_rate], rows)
    if difference and len(visible)>=10:
        raise ValueError('Insufficient space to disclose the percentage discrepancy.')
    return dict(periods=list(periods),rows=visible,reconciliation=spec.model_dump(),
                **({'rate_comparison':difference} if difference else {}))
