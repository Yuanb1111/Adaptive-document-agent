import pytest

from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft, _bind


def test_localization_keeps_original_source_spelling_and_hyperlink_runs():
    from pptx import Presentation
    from pptx.util import Inches
    from adaptive_document_agent.services.report_language import text_frames
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    for name, text in [('decision-basis:1', 'RMB161.3 million'), ('decision:links', 'Chart'),
                       ('brief:heading', 'Operating costs')]:
        shape = slide.shapes.add_textbox(0, 0, Inches(2), Inches(1))
        shape.name = name
        shape.text = text
    assert [frame.text for frame, _, _ in text_frames(deck)] == ['Operating costs']


def test_each_decision_exhibit_requires_its_own_original_page():
    blocks={'a':dict(page=1,text='Original evidence about orders.'),'b':dict(page=2,text='Cash is restricted.')}
    exhibits={'orders':{'pdf_pages':[1]},'cash':{'pdf_pages':[2]}}
    draft=DecisionDraft(title='Assessment',points=[
        dict(heading='Order visibility',judgment='The order base still needs monitoring.',
             source_block_ids=['a'],exhibit_ids=['orders']),
        dict(heading='Liquidity',judgment='Available cash depends on the restrictions.',
             source_block_ids=['b'],exhibit_ids=['cash'])])
    brief=_bind(draft,exhibits,blocks,3)
    assert brief.items[1].analysis_slide_ids==['cash']
    draft.points[1].exhibit_ids=['orders']
    with pytest.raises(ValueError,match='each linked exhibit'):
        _bind(draft,exhibits,blocks,3)


def test_reusing_a_slide_slot_for_another_finding_invalidates_its_brief_link():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.linked_decision_brief import linked_exhibits_match
    brief=SimpleNamespace(items=[SimpleNamespace(analysis_slide_ids=['slot1'])])
    def plan(finding,chart):
        return SimpleNamespace(slides=[SimpleNamespace(id='slot1',insight_ids=[finding],chart_ids=[chart])])
    previous=plan('margin','margin_series')
    assert linked_exhibits_match(brief,previous,plan('margin','margin_series'))
    assert not linked_exhibits_match(brief,previous,plan('cash','cash_series'))
    assert not linked_exhibits_match(brief,previous,plan('margin','another_segment'))


def test_reduced_selection_preserves_draft_text_and_rebinds_only_available_exhibits():
    from types import SimpleNamespace as NS
    from adaptive_document_agent.agent.linked_decision_brief import _bind_seed,surviving_decisions
    from adaptive_document_agent.models.executive_brief import ExecutiveBrief,ExecutiveBriefItem,BriefQuote
    pages=[NS(page_number=i,text=f'An original passage from page {i}.') for i in (1,2)]
    items=[ExecutiveBriefItem(label=f'Finding {i}',text='Monitor the specific financing terms.',
           analysis_slide_ids=targets,evidence=[BriefQuote(page=i,text=pages[i-1].text)])
           for i,targets in [(1,['one','two']),(2,['three'])]]
    original=ExecutiveBrief(items=items)
    plan=lambda ids:NS(slides=[NS(id=k,chart_ids=[k+'C'],insight_ids=[k+'I']) for k in ids])
    prior=plan(['one','two','three'])
    seed=surviving_decisions(original,prior,plan(['one','three']))
    assert [x.analysis_slide_ids for x in seed.items]==[['one'],['three']]
    assert original.items[0].analysis_slide_ids==['one','two']
    partial=surviving_decisions(original,prior,plan(['one']))
    assert [i.analysis_slide_ids for i in partial.items]==[['one'],[]]
    assert surviving_decisions(original,prior,plan([])) is None
    blocks,excerpts={},{}
    result=NS(document=NS(pages=pages))
    draft=_bind_seed(seed,blocks,excerpts,result)
    assert _bind(draft,{'one':{'pdf_pages':[1]},'three':{'pdf_pages':[2]}},blocks,3)==seed
    with pytest.raises(ValueError,match='Point 1'):
        _bind(_bind_seed(partial,blocks,excerpts,result),{'one':{'pdf_pages':[1]}},blocks,3)
    pages[0].text='A different disclosure.'
    with pytest.raises(ValueError,match='original PDF page'):
        _bind_seed(seed,{}, {},result)


def test_decision_heading_uses_the_same_limit_as_the_published_brief():
    from adaptive_document_agent.agent.linked_decision_brief import DecisionPoint
    from adaptive_document_agent.models.executive_brief import BRIEF_LABEL_LIMIT
    item=dict(judgment='Cash generation still depends on funding.',exhibit_ids=['cash'],source_block_ids=['p1_b1'])
    assert len(DecisionPoint(heading='A'*BRIEF_LABEL_LIMIT,**item).heading)==BRIEF_LABEL_LIMIT
    with pytest.raises(ValueError):
        DecisionPoint(heading='A'*(BRIEF_LABEL_LIMIT+1),**item)
