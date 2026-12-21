"""Regression cases for evidence-driven repair and the local source reader."""
from copy import deepcopy
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace as NS

import pymupdf
import pytest
from pptx import Presentation

from adaptive_document_agent.services.decision_balances import balance_grid
from adaptive_document_agent.services.decision_coverage import _repeated_balances
from adaptive_document_agent.services.decision_literals import bind_literals, calendar_spans
from adaptive_document_agent.services.decision_review import check_links
from adaptive_document_agent.services.decision_units import display_unit
from adaptive_document_agent.services.source_reading import _compose, _verify, _select
from tests.test_decision_balances import sources
from tests.test_decision_edition import proposal
from tests.test_failed_analysis_reruns import flow


def test_relink_only_a_unique_complete_group_during_compilation():
    draft = proposal()
    a = draft.exhibits[0]
    b = a.model_copy(deep=True)
    b.measures[1].series = 42
    draft.pages.append(b)
    p = draft.pages[0].points[0]
    p.supporting_series = [1,42]
    with pytest.raises(ValueError):
        check_links(draft)
    with pytest.raises(ValueError):
        check_links(draft,bind=True,strict=False)
    for other in draft.pages[0].points[1:]:
        other.supporting_series=[1,3]
    check_links(draft,bind=True,strict=True)
    assert p.exhibit == 2
    p.supporting_series = [3,42]
    with pytest.raises(ValueError):
        check_links(draft,bind=True,strict=True)


@pytest.mark.parametrize('unit,scale,expected',[
    ('RMB',1000,'RMB in thousands'),('USD',1000000,'USD in millions'),
    ('RMB in thousands',1000,'RMB in thousands'),('EUR',1,'EUR')])
def test_separate_header_scale_keeps_raw_spelling(unit,scale,expected):
    o=NS(raw_unit=unit,unit_scale=scale,unit='currency')
    assert display_unit(o)==expected and o.raw_unit==unit


def test_date_label_requires_matching_dated_cell_for_repeated_occurrences():
    day='April 30, 2025'
    book=dict(calendar_spans(1,day+' and '+day))
    book['cash']=dict(page=1,observation='cash',period='2025-04-30')
    assert bind_literals(day+' [[cash]]',[1],book,{1:day+' and '+day})=='[[p1d0]] [[cash]]'
    book['cash']['period']='2025-04-29'
    with pytest.raises(ValueError,match='ambiguous'):
        bind_literals(day+' [[cash]]',[1],book,{1:day+' and '+day})


def test_repeat_requires_same_dates_cells_and_assurance_on_another_cited_page():
    _,_,rows=sources()
    other=deepcopy(rows[4])
    other.table.rows[0].page=3
    for o in other.observations:
        o.id='copy-'+o.id
        o.evidence[0].page=3
    rows[77]=replace(other,key=77)
    target=NS(series=[77])
    assert not _repeated_balances(target,[4],rows,[2])
    assert _repeated_balances(target,[4],rows,[2,3])['77']['visible_series']==4
    other.observations[-1].audited_status='audited'
    assert not _repeated_balances(target,[4],rows,[2,3])


def test_dated_gap_keeps_literal_symbol_and_never_implies_a_numeric_change():
    _,ex,rows=sources()
    s=rows[4]
    t=s.table
    t.column_currencies=[None,'USD','USD','USD']
    t.column_scales=[None,1000,1000,1000]
    t.column_audit_statuses=['unknown','unknown','unknown','unaudited']
    t.column_types=['label','amount','amount','amount']
    for o in s.observations:
        o.dimensions['column_role']='amount'
    for n in (1,5):
        for o in rows[n].observations:
            o.dimensions['column_role']='amount'
    t.rows[0].cells[3]='–'
    rows[4]=replace(s,observations=s.observations[:-1])
    assert balance_grid(ex,rows,False)[3][2:]==['120','–','N/A']
    t.rows[0].cells[3]=''
    with pytest.raises(ValueError):
        balance_grid(ex,rows,False)


def test_source_file_keeps_literal_text_and_links_and_detects_changes():
    with pymupdf.open() as doc:
        for i in range(2):
            page=doc.new_page()
            page.insert_textbox((30,50,500,250),'This source passage contains a literal 14.7% and a year 2024. '
                                'The speaker can compare this complete sentence with its page.')
        data,entries=_compose(doc,'test','Source.pdf',[2,1],20)
        _verify(data,entries)
        assert entries[0][0]==2 and '14.7%' in entries[0][1]
        deck=Presentation(BytesIO(data))
        next(s for s in deck.slides[1].shapes if s.name=='excerpt').text='Altered'
        buf=BytesIO()
        deck.save(buf)
        with pytest.raises(ValueError):
            _verify(buf.getvalue(),entries)
        with pytest.raises(ValueError):
            _select(doc,[0],19)


def test_scan_only_mode_keeps_original_and_detail_without_inventing_text():
    with pymupdf.open() as doc:
        page=doc.new_page()
        page.draw_rect((20,30,250,240),fill=(.1,.2,.5))
        data,entries=_compose(doc,'test','Scan.pdf',None,20)
        _verify(data,entries)
        assert not entries[0][1] and entries[0][3]


def test_reported_rate_is_never_overwritten_and_needs_a_paired_cell():
    from adaptive_document_agent.services.decision_reconciliation import _published_rate_check
    from adaptive_document_agent.services.decision_evidence import Series
    from tests.test_decision_reconciliation import sample
    _,rows=sample()
    base,loss=rows[1],rows[2]
    t=base.table
    t.headers=[None,'Amount','% of Sales','Amount','% of Sales']
    t.column_periods=[None,'FY2022','FY2022','FY2023','FY2023']
    t.rows[0].cells=['Sales','400','100','600','100']
    t.rows[1].cells=['Loss','(100)','(25.1)','(120)','(20.0)']
    for row in (base,loss):
        for j,o in enumerate(row.observations):
            o.column_id=2*j+1
            o.evidence[0].column_label='Amount'
    rates=Series(11,tuple(deepcopy(loss.observations)),t)
    for j,o in enumerate(rates.observations):
        o.column_id=2*j+2
        o.raw_value=o.evidence[0].text=t.rows[1].cells[o.column_id]
        o.unit,o.raw_unit,o.currency,o.unit_scale='percent','%',None,1
        o.value=-25.1 if not j else -20
        o.evidence[0].column_label='% of Sales'
    proof=_published_rate_check(loss,base,rates,rows)
    assert proof['calculated']==['-25.0','-20.0']
    assert proof['periods']==['FY2022'] and rates.observations[0].raw_value=='(25.1)'
    with pytest.raises(ValueError):
        _published_rate_check(loss,base,rates,{})
    rates.observations[0].raw_value='(25.2)'
    with pytest.raises(ValueError):
        _published_rate_check(loss,base,rates,rows)


def test_explicit_local_mode_never_starts_model_analysis(flow,monkeypatch):
    from adaptive_document_agent.ui import app,source_reading
    flow.st.radio.return_value='Local source slides only'
    calls=[]
    monkeypatch.setattr(source_reading,'render_source_copy',lambda st,raw,name,**kwargs:calls.append((raw,name)))
    app.run_app()
    assert not flow.attempts and calls==[(b'first-pdf','Source.pdf')]


def test_local_download_is_session_bound_and_cached_by_pdf(flow,monkeypatch):
    from contextlib import nullcontext
    from adaptive_document_agent.ui.source_reading import render_source_copy
    from adaptive_document_agent.services import source_reading
    calls=[]
    def export(raw,**kwargs):
        calls.append(raw)
        return NS(payload=raw+b'-ppt')
    flow.st.spinner.return_value=nullcontext()
    monkeypatch.setattr(source_reading,'export_source_copy',export)
    for raw in (b'%PDF-a', b'%PDF-a', b'%PDF-b'):
        render_source_copy(flow.st,raw,'input.pdf')
        assert flow.st.download_button.call_args.kwargs['data']==raw+b'-ppt'
    assert calls==[b'%PDF-a',b'%PDF-b'] and not flow.attempts
