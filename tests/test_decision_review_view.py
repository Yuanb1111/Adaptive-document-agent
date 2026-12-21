"""Review and final PowerPoint must agree about every chart panel and table cell."""
from copy import deepcopy
from io import BytesIO

import pytest
from pptx import Presentation

from adaptive_document_agent.agent import decision_edition
from adaptive_document_agent.services import decision_review_view as rv
from adaptive_document_agent.services.decision_render import _matrix, _table, _exhibit_frame
from adaptive_document_agent.services.decision_evidence import catalogue, require_review
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH
from scripts.replay_decision_tables import compare_tables,check_dispute
from tests.test_decision_edition import evidence,proposal
from tests.test_decision_review import verdict
from tests.test_decision_reconciliation import sample


def inputs(monkeypatch):
    exhibit,rows=sample()
    draft=proposal()
    draft.pages=[draft.pages[0],exhibit]
    data=evidence()
    monkeypatch.setattr(rv,'_chinese',lambda result:False)
    monkeypatch.setattr(decision_edition,'_context',lambda result:{})
    record=dict(focus=dict(relevant=True),continuation_offsets={},page_budget={},pages=[1],
                coverage_locations=[],numeric_bindings={},audit=dict(statements={'1':{}},
                exhibits={'1':dict(slide=1,authored=2)}))
    return data,draft,rows,record


def test_one_complete_table_and_exact_period_proof(monkeypatch):
    data,draft,rows,record=inputs(monkeypatch)
    original=deepcopy(record)
    packet=decision_edition.review_inputs(data,draft,rows,record)
    assert packet['proposal']==draft.model_dump() and packet['physical_pages']=={1:'Source USD15'}
    assert 'selected' not in packet and 'statements' not in packet['structural_audit']
    assert packet['unused_catalogue']['windows']==[]
    view=packet['visible_exhibits']['1']
    assert view['native_table']==_matrix(draft.exhibits[0],rows,False)
    assert view['native_table'][4][-2:]==['–','50']
    mark,=view['printed_symbols']
    assert (mark['label'],mark['period'],mark['raw'],mark['page'])==('One-off costs','FY2022','–',1)
    assert view['row_sources'][4]['source_label']=='Adjusted loss'
    assert record==original


@pytest.mark.parametrize('damage',['omitted','zero','moved','unit','date','sign'])
def test_native_cell_drift_aborts_before_model_access(monkeypatch,damage):
    data,draft,rows,record=inputs(monkeypatch)
    monkeypatch.setattr(decision_edition,'restore',lambda *_:(draft,rows,record))
    monkeypatch.setattr(decision_edition,'_ask',lambda *_:pytest.fail('Called model before verifying table'))
    def changed(slide,*args):
        _table(slide,*args)
        table,=[s.table for s in slide.shapes if s.has_table]
        if damage=='omitted': table.cell(4,2).text=''
        if damage=='zero': table.cell(4,2).text='0'
        if damage=='moved': table.cell(4,2).text,table.cell(4,3).text='50','–'
        if damage=='unit': table.cell(4,1).text='EUR'
        if damage=='date': table.cell(0,2).text='FY2001'
        if damage=='sign': table.cell(2,2).text='100'
    monkeypatch.setattr(rv,'_table',changed)
    with pytest.raises(ValueError,match='differs from the source'):
        decision_edition.review_proposal(None,data,{},lambda _:None,True)


@pytest.mark.parametrize('layout',['charts','table','chart_table'])
def test_native_evidence_is_partitioned_without_losing_unused_rows(monkeypatch,layout):
    data,draft,_,record=inputs(monkeypatch)
    draft=proposal()
    draft.exhibits[0].layout=layout
    rows=catalogue(data)
    packet=decision_edition.review_inputs(data,draft,rows,record)
    other=packet['unused_catalogue']
    k=other['columns'].index('series')
    assert {item[k] for window in other['windows'] for item in window['rows']}==set(rows)-{1,3}
    item=packet['visible_exhibits']['1']
    assert [c['id'] for c in item.get('charts',[])]==[m.series for m in draft.exhibits[0].chart_measures]
    if layout!='table':
        first=item['charts'][0]
        assert (first['label'],first['source_row'])==('Price','Operating line 0')
        assert first['displayed_change']=='+230'
        assert first['caption'].split()==[ *rows[1].unit.split(), 'FY2023','vs','FY2022']
    if layout!='charts':
        assert item['native_table']==_matrix(draft.exhibits[0],rows,False)
        assert [s['series'] for s in item['table_sources']]==([3] if layout=='chart_table' else [1,3])


@pytest.mark.parametrize('damage',['swap','missing','move','unit','change','identity','duplicate'])
def test_chart_labels_and_units_must_belong_to_the_correct_panel(monkeypatch,damage):
    data,_,_,record=inputs(monkeypatch)
    draft,rows=proposal(),catalogue(data)
    monkeypatch.setattr(decision_edition,'restore',lambda *_:(draft,rows,record))
    monkeypatch.setattr(decision_edition,'_ask',lambda *_:pytest.fail('Model called for an invalid chart'))
    original=rv._charts
    def changed(slide,*args):
        original(slide,*args)
        shapes={s.name:s for s in slide.shapes}
        a,b=shapes['composed:label-0'],shapes['composed:label-1']
        if damage=='swap': a.text,b.text=b.text,a.text
        if damage=='missing': a.name='missing'
        if damage=='move': a.left=b.left
        if damage=='unit': shapes['composed:unit-0'].text='EUR'
        if damage=='change': shapes['composed:change-1'].text='-230'
        if damage=='identity': shapes['chart:decision_series_1'].name='chart:decision_series_3'
        if damage=='duplicate': b.name=a.name
    monkeypatch.setattr(rv,'_charts',changed)
    with pytest.raises(ValueError,match='chart'):
        decision_edition.review_proposal(None,data,{},lambda _:None,True)


def test_only_the_exact_successfully_replayed_review_can_be_sent(monkeypatch):
    from scripts.run_live_checkpoint import verify_replay_request
    data,draft,rows,record=inputs(monkeypatch)
    packet=decision_edition.review_inputs(data,draft,rows,record)
    digest=decision_edition.offline_request_digest(packet)
    replay=dict(mode='offline_review',status='passed',qa='passed',calls=0,publication_approved=False,
                source='pdf',checksum='compiled',request_sha256=digest)
    messages=decision_edition._messages(decision_edition._review_instructions(packet),packet)
    assert verify_replay_request(replay,'pdf','compiled',messages)==digest
    for change in [dict(mode='live'),dict(status='failed'),dict(qa='skipped'),dict(calls=1),
                   dict(publication_approved=True),dict(source='other'),dict(checksum='other')]:
        with pytest.raises(ValueError,match='offline replay'):
            verify_replay_request({**replay,**change},'pdf','compiled',messages)
    for index in (0,1):
        altered=deepcopy(messages)
        altered[index]['content']+=' changed'
        with pytest.raises(ValueError,match='offline replay'):
            verify_replay_request(replay,'pdf','compiled',altered)


def test_disputed_response_still_rejected_and_export_must_match(monkeypatch):
    data,draft,rows,record=inputs(monkeypatch)
    view=rv.visible_exhibits(data,draft,rows)
    ex=draft.exhibits[0]
    deck=Presentation(BUNDLED_TEMPLATE_PATH)
    slide,top,bottom,_=_exhibit_frame(deck,1,ex)
    record['audit']['exhibits']['1']['slide']=len(deck.slides)
    _table(slide,ex,rows,top,bottom,False)
    buf=BytesIO()
    deck.save(buf)
    compared=compare_tables(buf.getvalue(),record,view)
    response=verdict('minor')
    response.evidence_supported=False
    response.supported_exhibits=[]
    response.findings[0].category='evidence'
    response.findings[0].authored_pages=[2]
    check_dispute(draft,record,response,compared)
    with pytest.raises(ValueError,match='rejected'):
        require_review(draft,response,pages=[1])
    response.findings[0].severity='major'
    with pytest.raises(ValueError):
        check_dispute(draft,record,response,compared)
    view['1']['native_table'][4][2]='0'
    with pytest.raises(ValueError,match='differ'):
        compare_tables(buf.getvalue(),record,view)
