"""Typed evidence checks for mixed financial tables and shared periods."""
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.services.decision_evidence import quoted_figures
from adaptive_document_agent.services.decision_quantities import quantity_sources, figure_tokens
from tests.test_decision_edition import evidence


MARGINS = 'For the six months ended June 30, 2023 and 2024, gross profit margin was 39.1% and 43.9%.'


def table_data():
    data = evidence()
    source = data.document.pages[0]
    table = source.tables[0]
    table.headers = ['Metric','Amount','%of Revenue','Amount','%of Revenue']
    table.column_types = ['label','amount','percentage','amount','percentage']
    table.column_scales = [None,1000,1,1000,1]
    table.column_currencies = [None,'USD',None,'USD',None]
    table.unit_header = 'USD in thousands, except percentages'
    table.column_periods = [None,'6M2023','6M2023','6M2024','6M2024']
    source.text = ('Six months ended June 30, 2023 2024 Amount %of Revenue Amount %of Revenue '
                   'USD in thousands, except percentages. Gross profit 39.1 39.1 43.9 43.9')
    table.rows = table.rows[:1]
    table.rows[0].cells = ['Gross profit','39.1','39.1','43.9','43.9']
    data.observations = data.observations[:4]
    for j,o in enumerate(data.observations,1):
        o.metric_original = 'Gross profit'
        o.period, o.period_type = table.column_periods[j], 'interim_flow'
        o.raw_value = table.rows[0].cells[j]
        o.unit_scale = table.column_scales[j]
        o.currency = table.column_currencies[j]
        if not j % 2:
            o.raw_unit, o.unit = '%','percent'
            o.dimensions = {'column_role':'percentage'}
        o.value = float(o.raw_value)*o.unit_scale
        proof = o.evidence[0]
        proof.row_label, proof.column_label, proof.text = 'Gross profit',table.headers[j],o.raw_value
    return data


def bind(data, text):
    proofs=[]
    src = {p.page_number:p.text for p in data.document.pages}
    index = quoted_figures(data, set(src))
    assert quantity_sources(text,[1],src,observations=index,proofs=proofs)=={1}
    return proofs


def test_shared_interim_headers_and_amounts_are_separate():
    data = table_data()
    cells = bind(data, MARGINS)
    assert [(p['column'],p['period'],p['value']) for p in cells] == [(2,'6M2023',39.1),(4,'6M2024',43.9)]
    assert all(p['header']=='%of Revenue' and p['kind']=='percent' for p in cells)
    values = bind(data, MARGINS.replace(' margin','').replace('39.1%', 'USD39.1 thousand')
                  .replace('43.9%', 'USD43.9 thousand'))
    assert [(p['column'],p['value']) for p in values] == [(1,39100),(3,43900)]


@pytest.mark.parametrize('bad', [
    MARGINS.replace('39.1% and 43.9%','43.9% and 39.1%'),
    MARGINS.replace('six months ended June 30, ', 'years '),
    MARGINS.replace('39.1%','39.10%'),
    MARGINS.replace('39.1%','39.1 days'),
    MARGINS.replace('39.1%','39.1x'),
    MARGINS.replace('gross profit','operating profit'),
    MARGINS.replace('June 30','March 31'),
    MARGINS.replace('39.1%','-39.1%'),
])
def test_same_digits_do_not_authorize_the_wrong_dimension(bad):
    with pytest.raises(ValueError,match='quantity'):
        bind(table_data(),bad)


@pytest.mark.parametrize('issue', ['wrong_denominator','currency','scale','unresolved','duplicate','column_role'])
def test_reject_mismatched_percentage_metadata(issue):
    data = table_data()
    table = data.document.pages[0].tables[0]
    o = data.observations[1]
    if issue=='wrong_denominator':
        table.headers[2] = o.evidence[0].column_label = '% of assets'
    if issue=='scale':
        table.column_scales[2]=1000
    if issue=='currency':
        table.column_currencies[2]='USD'
    if issue=='unresolved':
        table.rows[0].alignment_status='ambiguous'
    if issue=='duplicate':
        data.observations.append(o.model_copy(update={'id':'duplicate'}))
    if issue=='column_role':
        table.headers[2] = o.evidence[0].column_label = 'Amount'
    with pytest.raises(ValueError,match='quantity'):
        bind(data,MARGINS)


@pytest.mark.parametrize('kind,metric,display,quoted,wrong',[
    ('multiple','Current ratio','x','39.1x','39.1 days'),
    ('multiple','Quick ratio','x','39.1 times','39.1%'),
    ('days','Inventory turnover days','days','39.1 days','39.1×'),
])
def test_verified_row_units_without_currency_scale(kind,metric,display,quoted,wrong):
    data = table_data()
    table = data.document.pages[0].tables[0]
    o = data.observations[1]
    table.headers[2] = o.evidence[0].column_label = 'column_3'
    table.column_types[2] = 'amount'
    table.rows[0].cells[0] = o.evidence[0].row_label = metric
    o.unit, o.metric_original, o.raw_unit, o.display_unit = kind,metric,None,display
    o.dimensions = {'column_role':'amount'}
    text = 'For the six months ended June 30, 2023, '+metric.removesuffix(' days')+' was '+quoted+'.'
    cell, = bind(data,text)
    assert (cell['kind'],cell['unit'],cell['raw'])==(kind,display,'39.1')
    with pytest.raises(ValueError,match='quantity'):
        bind(data,text.replace(quoted,wrong))
    assert figure_tokens(quoted)!=figure_tokens(wrong)


def test_other_pages_cannot_suppress_percent_header_validation():
    data = table_data()
    def line(x,y,text):
        return dict(text=text,bbox=[x,y,x+10,y+6])
    page=NS(page_number=5,text_blocks=[dict(lines=[line(70,12,'2023'),line(100,5,'Share'),line(100,12,'(%)')]),
                                      dict(lines=[line(10,50,'Item A'),line(100,50,'39.1')])])
    proofs=[]
    quantity_sources('Share in 2023 was 39.1%', [5], {5:'Share 2023 (%) Item A 39.1'},
                     observations=quoted_figures(data,{1,5}),originals={5:page},proofs=proofs)
    assert len(proofs)==1 and proofs[0]['page']==5
