"""Reconstruct physical introductions and jump targets from the native file."""
from io import BytesIO
import json
from types import SimpleNamespace as NS

from pptx import Presentation
import pytest

from adaptive_document_agent.services.decision_evidence import (
    budget_for, catalogue, digest, limits_with_introduction,
)
from adaptive_document_agent.services.decision_render import _exhibit, _narrative, verify_saved
from adaptive_document_agent.services.decision_review import audit_plan
from adaptive_document_agent.services.summary_export import verify_summary_export
from adaptive_document_agent.services.summary_pagination import (
    introduction_pages, render_reviewed_summary, item_locations,
)
from scripts.replay_decision_draft import verify_writer_budget
from tests.test_decision_edition import evidence, proposal
from tests.test_presentation_brief import blank_deck


def sample():
    result=evidence()
    company=result.presentation_plan.company
    result.presentation_plan.slides=[]
    result.presentation_export_trace=[]
    result.charts=[]
    result.profile.source_coverage=None
    limit=NS(kind='slide_limit',resolution='resolved',slide_section='report',slide_scope='all',max_slides=20)
    result.profile.report_requirements=NS(items=[limit],copy_translations={},summary_copy_translations={})
    parts=[]
    for n in range(2):
        parts.append(NS(id=str(n),role='content'))
        item=NS(label='Group '+str(n),text='The complete original passage for group '+str(n)+'.',
                part_ids=[str(n)],source_pages=[1],display=None)
        company.summary_pages.append(NS(id='page'+str(n),title='Operations',compact=True,
            items=[item],placement='body',model_dump_json=lambda:'{}'))
    company.summary_review=NS(parts=parts,max_intro_slides=5,audience_part_ids=None,
                              audience_selection={},model_dump_json=lambda:'{}')
    return result


@pytest.mark.parametrize('case',['shared','separate','supporting','translated','unbounded','continuations'])
def test_measured_items_follow_native_export(case):
    result=sample()
    company=result.presentation_plan.company
    pages=company.summary_pages
    if case=='separate':
        pages[1].title='Other issues'
    if case=='supporting':
        pages[1].placement='appendix'
    if case=='translated':
        result.profile.report_requirements.summary_copy_translations={'page1:0':'完整的译文。'}
    if case=='unbounded':
        result.profile.report_requirements.items=[]
    if case=='continuations':
        pages[1].items[0].text=' '.join(['The terms affect sales and customer retention.']*55)
        company.summary_review.max_intro_slides=None
    planned=introduction_pages(result)
    deck=blank_deck()
    render_reviewed_summary(deck,result,decision=True)
    loaded=Presentation(BytesIO(save(deck)))
    actual=item_locations(loaded)
    assert tuple(tuple(v) for v in actual.values())==planned
    assert len(planned)==len(loaded.slides)
    assert budget_for(result)['authorable_pages']==18-len(planned)
    assert set(verify_summary_export(loaded,result))=={'0','1'}
    if case=='continuations':
        assert len(planned)>2 and any(s[-1]>1 for group in planned for s in group)
    else:
        assert len(planned)==(2 if case in ('separate','unbounded') else 1)


def save(deck):
    stream=BytesIO()
    deck.save(stream)
    return stream.getvalue()


@pytest.mark.parametrize('offset',[0,1,2])
def test_verified_native_locations_and_links(monkeypatch,offset):
    result,draft=sample(),proposal()
    for p in draft.pages[0].points:
        p.supporting_series=[1,3]
    draft.introduction_after=offset
    rows=catalogue(result)
    record=dict(page_budget=budget_for(result),total_limit=20,numeric_bindings={},pages=[1])
    record['audit']=audit_plan(result,draft,NS(topics=[]),record,rows)
    result.decision_edition=record
    monkeypatch.setattr('adaptive_document_agent.services.decision_render.checked_edition',
                        lambda _: (draft,rows))
    monkeypatch.setattr('adaptive_document_agent.services.compact_evidence.check_archive',lambda *_:None)
    deck=blank_deck()
    blank=lambda:deck.slides.add_slide(deck.slide_layouts[6])
    blank()
    links=[]
    for i in range(3):
        if i==offset:
            render_reviewed_summary(deck,result,decision=True)
        if i==0:
            _narrative(deck,result,1,draft.pages[0],draft,rows,links)
        if i==1:
            target=_exhibit(deck,result,1,draft.pages[1],rows)
    end=blank()
    for heading,_ in links:
        heading.click_action.target_slide=target
    assert record['audit']['counts']['total']==len(deck.slides)==5
    exhibit=record['audit']['exhibits']['1']
    assert exhibit['slide']==(3 if offset==2 else 4)
    verify_saved(save(deck),result)
    exhibit['slide']+=1
    with pytest.raises(ValueError,match='exhibit position'):
        verify_saved(save(deck),result)
    exhibit['slide']-=1
    links[0][0].click_action.target_slide=end
    with pytest.raises(ValueError,match='wrong exhibit'):
        verify_saved(save(deck),result)
    links[0][0].click_action.target_slide=target
    body=next(s for s in deck.slides[offset+1].shapes if s.name=='brief:body')
    body.text='A different claim.'
    with pytest.raises(ValueError,match='missing'):
        verify_saved(save(deck),result)


def test_intro_limit_is_on_the_native_pages():
    result=sample()
    company=result.presentation_plan.company
    company.summary_review.max_intro_slides=1
    assert budget_for(result)['reserved_introduction']==1
    company.summary_pages[1].title='Other'
    with pytest.raises(ValueError,match='limit'):
        budget_for(result)


def test_exact_legacy_preflight_only(tmp_path):
    result=sample()
    basis=dict(agenda={'evidence':'original'},budget=limits_with_introduction(result,2))
    original=dict(version=1,state='awaiting_draft',basis=basis,checksum=digest(basis))
    current=dict(basis,budget=budget_for(result))
    measured=dict(original,basis=current,checksum=digest(current))
    assert original['checksum']!=measured['checksum']
    path=tmp_path/'old.json'
    path.write_text(json.dumps(original))
    verify_writer_budget(result,measured,original['checksum'],path)
    with pytest.raises(ValueError,match='original writer'):
        verify_writer_budget(result,measured,original['checksum'],None)
    for change in (dict(agenda={'evidence':'changed'}),dict(budget=limits_with_introduction(result,3))):
        altered=dict(basis,**change)
        path.write_text(json.dumps(dict(original,basis=altered,checksum=digest(altered))))
        with pytest.raises(ValueError,match='Writer inputs'):
            verify_writer_budget(result,measured,digest(altered),path)
