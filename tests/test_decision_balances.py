"""Explicit point-in-time comparisons, including the forward-looking planning boundary."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.models.decision import Exhibit
from adaptive_document_agent.services.decision_balances import (
    balance_windows, balance_context, balance_grid, split_rows,
)
from adaptive_document_agent.services.decision_coverage import evidence_directory
from adaptive_document_agent.services.decision_evidence import catalogue, check_plan
from adaptive_document_agent.services.decision_layout import editorial_fields
from adaptive_document_agent.services.decision_review_view import native_tables, visible_exhibits
from tests.test_decision_edition import evidence, proposal


def sources():
    data=evidence()
    annual=data.document.pages[0].tables[0]
    annual.column_periods=[None,'FY2022','FY2023','FY2024']
    dated=deepcopy(annual)
    dated.table_id='snapshots'
    dated.column_periods=[None,'2023-12-31','2024-12-31','2025-02-28']
    data.document.pages.append(NS(page_number=2,tables=[dated],text='Balances as of February'))
    original=data.observations
    data.observations=[]
    for o in original:
        j=o.column_id
        if j>3:
            continue
        o.period=annual.column_periods[j]
        o.period_type='fiscal_year'
        data.observations.append(o)
    for o in list(data.observations):
        q=o.model_copy(deep=True)
        q.id='snapshot-'+o.id
        q.table_id=q.evidence[0].table_id=dated.table_id
        q.evidence[0].page=dated.rows[q.row_id].page=2
        q.period=q.as_of_date=dated.column_periods[q.column_id]
        q.period_type='balance_sheet_date' if q.row_id==0 else 'point_in_time'
        if q.column_id==3:
            q.audited_status='unaudited'
        data.observations.append(q)
    rows=catalogue(data)
    ex=Exhibit(layout='annual_and_balances',title='Liquidity',takeaway='Check interim balances.',
        implication='Latest balances are unaudited.',
        measures=[dict(series=k,label=name) for k,name in [(1,'Annual'),(4,'First'),(5,'Second')]])
    return data,ex,rows


def test_preflight_groups_latest_actual_dates_without_guessing_prior_year_end():
    data,ex,rows=sources()
    focus=NS(disclosures=[NS(series=[4,5]),NS(topic='Qualitative')])
    packet=evidence_directory({1:'Annual',2:'Latest'},rows)
    block,=packet['balance_windows']
    assert block['dates']==['2024-12-31','2025-02-28']
    assert [r['series'] for r in block['rows']]==[4,5,6]
    first=block['rows'][0]
    assert first['assurance'][-1]=='unaudited'
    assert first['amounts']==['120','80'] and first['change']=='-40'
    assert balance_context(focus,rows)=={2}
    assert balance_context(NS(disclosures=[NS(series=[1])]),rows)==set()
    assert not balance_windows({1:rows[1]})


def test_native_headers_signed_change_and_independent_review(monkeypatch):
    data,ex,rows=sources()
    monkeypatch.setattr('adaptive_document_agent.services.decision_review_view._chinese',lambda res:False)
    draft=proposal()
    draft.pages.append(ex)
    check_plan(data,draft,rows,[1,2])
    native=visible_exhibits(data,draft,rows)['2']
    matrix=native['native_table']
    assert matrix==balance_grid(ex,rows,False)
    assert matrix[0][2:]==['FY2022','FY2023','FY2024']
    assert matrix[1][2:]==['(110)','120','80']
    assert matrix[2][2:]==['2024-12-31','2025-02-28 (unaudited)','Change']
    assert matrix[3][2:]==['120','80','-40']
    assert native['dated_balances'][0]['assurance'][-1]=='unaudited'
    assert len(native['dated_balances'][0]['observations'])==2
    assert native['pdf']==[1,2]
    assert rows[4].periods==('2023-12-31','2024-12-31','2025-02-28')
    ex.layout='table'
    with pytest.raises(ValueError,match='mixes'):
        check_plan(data,draft,rows,[1,2])


def test_balances_alone_and_signed_lexemes():
    _,ex,rows=sources()
    ex.layout='balances'
    ex.measures.pop(0)
    s=rows[4]
    o=s.observations[-2]
    o.raw_value=o.evidence[0].text=s.table.rows[o.row_id].cells[o.column_id]='(120)'
    o.value=-120000
    matrix=native_tables([ex],rows,True)[1]
    assert matrix[0]==['期末余额','单位','2024-12-31','2025-02-28（未经审计）','变动额']
    assert matrix[1][2:]==['(120)','80','+200']


@pytest.mark.parametrize('problem',[
    'scale','currency','wrong_entity','flow','ambiguous','invalid_date','date_mismatch','year_window',
    'no_dates','as_of','unresolved','tampered','shuffled','unmatched_end','no_annual','single'])
def test_no_unverified_or_incompatible_window(problem):
    _,ex,rows=sources()
    s=rows[4]
    o=s.observations[-1]
    if problem=='scale': o.unit_scale=1
    if problem=='currency': o.currency='CNY'
    if problem=='wrong_entity': o.entity='Another'
    if problem=='flow': o.period_type='interim_flow'
    if problem=='ambiguous': o.as_of_date=None
    if problem=='invalid_date':
        o.as_of_date=o.period=s.table.column_periods[3]='2025-02-30'
    if problem=='date_mismatch': o.as_of_date='2025-01-31'
    if problem=='year_window': rows[1].observations[0].period_type='interim_flow'
    if problem=='no_dates': ex.measures=[ex.measures[0]]*3
    if problem=='as_of': rows[1].observations[-1].as_of_date='2024-12-31'
    if problem=='unresolved': s.table.rows[o.row_id].alignment_status='ambiguous'
    if problem=='tampered': s.table.rows[o.row_id].cells[3]='0'
    if problem=='shuffled': ex.measures.reverse()
    if problem=='unmatched_end':
        from dataclasses import replace
        t=deepcopy(s.table)
        o.period=o.as_of_date=t.column_periods[3]='2025-02-27'
        rows[4]=replace(s,table=t)
    if problem=='no_annual': ex.measures.pop(0)
    if problem=='single': ex.measures.pop()
    with pytest.raises(ValueError):
        split_rows(ex,rows)


def test_two_headers_are_budgeted_before_table_serialization():
    _,ex,rows=sources()
    draft=proposal()
    ex.measures=[ex.measures[0] for _ in range(6)]+[ex.measures[1] for _ in range(6)]
    ex.takeaway='Short clauses. '*8
    ex.title='Brief. '*10
    ex.implication='Check available resources. '*12
    draft.pages.append(ex)
    pending={name:spec['maximum_lines'] for name,_,_,spec in editorial_fields(draft)}
    assert pending['pages.2.title']==pending['pages.2.takeaway']==1
    assert pending['pages.2.implication']==2
    with pytest.raises(ValueError):
        Exhibit.model_validate(dict(ex.model_dump(),layout='table'))


@pytest.mark.parametrize('count', [12, 14, 16])
def test_dense_native_rows_fit_including_both_vertical_insets(count):
    from pptx import Presentation
    from adaptive_document_agent.services.decision_render import _exhibit_frame, _table
    from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH
    from tests.test_body_data_index_v134 import roundtrip
    _,ex,rows=sources()
    ex.measures=[ex.measures[0]]*6+[ex.measures[1]]*(count-6)
    ex=Exhibit.model_validate(ex.model_dump())
    deck=Presentation(BUNDLED_TEMPLATE_PATH)
    slide,top,bottom,_=_exhibit_frame(deck,1,ex)
    _table(slide,ex,rows,top,bottom,False)
    shape,=[s for s in roundtrip(deck).slides[-1].shapes if s.has_table]
    assert (shape.top+shape.height)/914400 <= bottom+.0001
    assert len(shape.table.rows)==count+2
    for row in shape.table.rows:
        for cell in row.cells:
            insets=cell.margin_top.inches+cell.margin_bottom.inches
            font=cell.text_frame.paragraphs[0].font.size.pt
            assert font*1.20/72+insets <= row.height.inches
