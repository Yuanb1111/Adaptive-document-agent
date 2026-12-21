"""Reporting-period and cross-page arithmetic checks on synthetic disclosures."""
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.services.decision_evidence import quoted_figures
from adaptive_document_agent.services.decision_periods import flow_matches
from adaptive_document_agent.services.decision_quantities import quantity_sources
from tests.test_decision_edition import evidence


def disclosures():
    data = evidence()
    example = data.observations[0]
    data.observations.clear()
    data.document.pages.clear()
    for number, labels, amounts in (
            (4, ['Service income'], [['120','90']]),
            (7, ['Service income by channel','Service A','Service B','Total'],
             [[None,None],['134','70'],['(14)','20'],['120','90']])):
        table = NS(table_id=str(number), page=number, rows=[], headers=['Metric','Year','Interim'],
                   column_periods=[None,'FY2023','6M2024'], column_scales=[None,1000,1000],
                   column_currencies=[None,'USD','USD'],unit_header='USD in thousands')
        page = NS(page_number=number, tables=[table], text='Year ended December 31, 2023 and '
                  'Six months ended June 30, 2024 (USD in thousands) Service income 120 90')
        data.document.pages.append(page)
        for i, (label, values) in enumerate(zip(labels, amounts)):
            table.rows.append(NS(cells=[label,*values],page=number,alignment_status='resolved'))
            if number == 7 and i not in (1,2):
                continue
            for j,raw in enumerate(values,1):
                item = example.model_copy(deep=True)
                item.id = f'{number}-{i}-{j}'
                item.table_id = table.table_id
                item.row_id, item.column_id = i,j
                item.metric_original = label
                item.parent_section = labels[0] if number == 7 else None
                item.period = table.column_periods[j]
                item.period_type = 'fiscal_year' if j==1 else 'interim_flow'
                item.raw_value = raw
                item.value = int(raw.replace('(','-').replace(')',''))*1000
                proof = item.evidence[0]
                proof.page, proof.table_id, proof.text = number, table.table_id, raw
                proof.row_label, proof.column_label = label, table.headers[j]
                data.observations.append(item)
    return data


CLAIM = ('Service income was USD120 thousand in 2023 and USD90 thousand '
         'in the six months ended June 30, 2024.')


def bind(data, text=CLAIM, cited=(7,)):
    raw = {p.page_number:p.text for p in data.document.pages}
    proofs = []
    linked = quantity_sources(text,cited,raw,observations=quoted_figures(data,set(cited)),proofs=proofs)
    return linked,proofs


def test_printed_totals_link_to_one_existing_named_row_and_keep_raw_components():
    data = disclosures()
    original = [o.model_dump() for o in data.observations]
    linked, proofs = bind(data)
    assert linked == {7}
    assert [(a['page'],a['metric'],a['period']) for a in proofs] == [
        (4,'Service income','FY2023'),(4,'Service income','6M2024')]
    details = [p['breakdowns'][0] for p in proofs]
    assert [(d['page'],d['raw'],d['sum']) for d in details] == [(7,'120','120'),(7,'90','90')]
    assert details[0]['components'][-1]['raw']=='(14)'
    assert original == [o.model_dump() for o in data.observations]
    assert bind(data,cited=(4,7))[0] == {4,7}
    assert len(bind(data,cited=(4,7))[1]) == 2


@pytest.mark.parametrize('issue', ['date','swapped','duration','annual','context','entity','missing',
                                   'mismatch','currency','column','raw','duplicate','unresolved','no_named'])
def test_cannot_borrow_an_unverified_total_or_incompatible_period(issue):
    data = disclosures()
    claim = CLAIM
    table = data.document.pages[1].tables[0]
    if issue=='date':
        claim = claim.replace('June 30','March 31')
    if issue=='swapped':
        claim = claim.replace('USD90','USD120').replace('USD120','USD90',1)
    if issue=='duration':
        claim = claim.replace('six months','three months')
    if issue=='annual':
        claim = claim.replace('six months ended June 30, ','year ')
    if issue=='context':
        table.rows[0].cells[0] = 'Different metric'
    if issue=='entity':
        data.observations[0].entity = 'Parent'
    if issue=='missing':
        table.rows[1].cells[1] = '—'
    if issue=='mismatch':
        table.rows[1].cells[1] = '135'
        item = data.observations[2]
        item.raw_value = item.evidence[0].text = '135'
        item.value = 135000
    if issue=='currency':
        table.column_currencies[1]='HKD'
    if issue=='column':
        table.column_periods[1]='6M2023'
    if issue=='raw':
        table.rows[-1].cells[1]='121'
    if issue=='duplicate':
        data.observations.append(data.observations[0].model_copy(update={'id':'also'}))
    if issue=='unresolved':
        table.rows[-1].alignment_status='ambiguous'
    if issue=='no_named':
        data.observations.pop(0)
    with pytest.raises(ValueError,match='quantity'):
        bind(data,claim)


def test_ordinary_annual_and_interim_cells_do_not_need_a_breakdown():
    data = disclosures()
    linked, proofs = bind(data,cited=(4,))
    assert linked == {4}
    assert [a['value'] for a in proofs] == [120000,90000]
    assert all('breakdowns' not in a for a in proofs)


def test_compact_periods_require_a_bound_table_column():
    claim = 'Service income was USD120 thousand in FY2023 and USD90 thousand in 6M2024.'
    assert [p['period'] for p in bind(disclosures(),claim)[1]] == ['FY2023','6M2024']
    with pytest.raises(ValueError):
        bind(disclosures(),claim.replace('6M2024','FY2024'))
    with pytest.raises(ValueError):
        bind(disclosures(),'Income increased in FY2023.')


@pytest.mark.parametrize('label,period,expected',[
    ('in 2023','FY2023',True),('in 2023','6M2023',False),
    ('in FY2023','FY2023',True), ('6M2024','6M2024',True),
    ('in the six months ended June 30, 2024','6M2024',True),
    ('in the six months ended June 30, 2024','FY2024',False),
    ('at June 30, 2024','6M2024',False), ('at June 30, 2024','FY2024',False),
    ('year ended December 31, 2023','FY2023',True),
    ('in the six months ended March 31, 2024','6M2024',False)])
def test_explicit_period_scope(label,period,expected):
    assert flow_matches(period,label,[],0,'Year ended December 31, Six months ended June 30') is expected
