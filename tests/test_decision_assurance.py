"""Audit status follows verified source columns through rendering and independent review."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent import decision_edition
from adaptive_document_agent.services.decision_assurance import check_dated_copy, reviewed_headers
from adaptive_document_agent.services.decision_balances import balance_grid
from adaptive_document_agent.services.decision_review_view import native_tables
from tests.test_decision_balances import sources
from tests.test_decision_edition import proposal


def linked():
    data,ex,rows=sources()
    draft=proposal()
    draft.pages[1]=ex
    p=draft.pages[0].points[0]
    draft.pages[0].points=[p]
    p.supporting_series=[4,5]
    p.text='The closing balance is lower.'
    bindings={'1.1':{'cells':[dict(calendar=[2025,2,28])]}}
    return data,draft,rows,bindings


def test_column_authority_and_no_upgrade(monkeypatch):
    data,draft,rows,_=linked()
    ex=draft.exhibits[0]
    t=rows[4].table
    t.column_audit_statuses=['unknown','unknown','unknown','unaudited']
    for s in (rows[4],rows[5]):
        s.observations[-1].audited_status='unknown'
    original=deepcopy(t.rows)
    matrix=native_tables([ex],rows,False)[1]
    assert matrix[2][2:]==['2024-12-31','2025-02-28 (unaudited)','Change']
    assert matrix[0][2:]==['FY2022','FY2023','FY2024']
    monkeypatch.setattr('adaptive_document_agent.services.decision_render._chinese',lambda _:False)
    assert reviewed_headers(data,draft,rows)=={'1':matrix[2][2:4]}
    assert t.rows==original and rows[4].observations[-1].audited_status=='unknown'
    t.column_audit_statuses[2]='audited'
    assert balance_grid(ex,rows,True)[2][2:] == ['2024-12-31（已审计）','2025-02-28（未经审计）','变动额']


@pytest.mark.parametrize('case',['mixed','conflict','unknown_code','missing_column','unspecified'])
def test_never_assume_uniform_audit(case):
    _,draft,rows,_=linked()
    t=rows[4].table
    if case=='mixed':
        rows[4].observations[-1].audited_status='audited'
    if case=='conflict':
        t.column_audit_statuses=['unknown']*3+['audited']
    if case=='unknown_code':
        rows[4].observations[-1].audited_status='guess'
    if case=='missing_column':
        t.column_audit_statuses=['unknown']*3
    if case=='unspecified':
        rows[4].observations[-1].audited_status='unknown'
    with pytest.raises(ValueError,match='audit'):
        native_tables(draft.exhibits,rows,False)


@pytest.mark.parametrize('label',['UNAUDITED','未经审计','未經審核','unaudited'])
def test_explicit_qualification_in_linked_point(label):
    _,draft,rows,b=linked()
    draft.pages[0].points[0].text+=f' ({label})'
    check_dated_copy(draft,rows,b)


@pytest.mark.parametrize('citation',[dict(calendar=[2025,2,28]),dict(calendar=[2025,2,None]),
                                    dict(observation='snapshot-o0-3')])
def test_missing_caption_is_blocked_before_paid_review(monkeypatch,citation):
    data,draft,rows,_=linked()
    bindings={'1.1':{'cells':[citation]}}
    record=dict(numeric_bindings=bindings)
    draft.pages[0].points[0].text='The figure is audited.'
    monkeypatch.setattr(decision_edition,'restore',lambda *_:(draft,rows,record))
    monkeypatch.setattr(decision_edition,'_ask',lambda *_:pytest.fail('Model called before qualification check'))
    with pytest.raises(ValueError,match='unaudited'):
        decision_edition.review_proposal(None,data,{},lambda _:None,True)


def test_no_qualification_inferred_for_other_date_or_annual_rows():
    _,draft,rows,b=linked()
    check_dated_copy(draft,rows,{'1.1':{'cells':[dict(calendar=[2024,12,31])]}})
    draft.pages[0].points[0].supporting_series=[1]
    check_dated_copy(draft,rows,b)


def test_trailing_label_on_first_of_several_balances_is_insufficient():
    _, draft, rows, b = linked()
    point = draft.pages[0].points[0]
    cells = b['1.1']['cells']
    cells[0]['display'] = 'February 28, 2025'
    cells.extend([dict(display='USD10'), dict(display='USD15')])
    point.text = 'At February 28, 2025 cash was USD10 (unaudited). Deposits were USD15.'
    with pytest.raises(ValueError, match='unaudited'):
        check_dated_copy(draft, rows, b)
    point.text += ' (unaudited)'
    check_dated_copy(draft, rows, b)
    point.text = 'Unaudited balances at February 28, 2025 included USD10 cash and USD15 deposits.'
    check_dated_copy(draft, rows, b)
