import pytest

from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft, _bind


@pytest.mark.parametrize('fault', ['fits', 'overflow', 'missing', 'foreign'])
def test_oversized_decision_rewrites_both_sentences_within_the_existing_retry(fault):
    import json
    from adaptive_document_agent.agent.brief_decision_compression import fit_decisions
    from adaptive_document_agent.agent.linked_decision_brief import ProposedPoint
    from tests.test_compact_summary_v111 import fixture
    result, _, _ = fixture(2)
    page = result.document.pages[0]
    lead = 'The delivery forecast depends on training.'
    condition = 'In 2024, staff needed training before scheduling.'
    foreign = 'Training covers 24 staff.'
    page.text = lead + ' ' + condition + '\n' + foreign
    blocks = {'a':dict(page=page.page_number, text=lead + ' ' + condition),
              'b':dict(page=page.page_number, text=foreign)}
    patch = ProposedPoint(heading='Schedule', judgment=lead * 14, exhibit_ids=['delivery'], source_block_ids=['a'])
    sibling = ProposedPoint(heading='Training', judgment=foreign * 20, exhibit_ids=['training'], source_block_ids=['b'])
    oversized = ['x' * 624, 'y' * 516]
    calls = []

    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            calls.append(packet)
            if len(calls) == 1:
                return schema(point_0=oversized, point_1=[foreign])
            assert list(packet) == ['point_0']
            point = packet['point_0']
            assert point['oversized_lengths'] == [624, 516] and 'rejected' not in point
            assert point['source'] == {'a':blocks['a']} and point['draft'] == patch.judgment
            assert point['prior_review_questions'] == [['Check timing.']]
            assert point['issue'] == ['Explain the condition.']
            value = {'fits':condition, 'overflow':'z' * (475 - len(lead)),
                     'missing':' ', 'foreign':foreign}[fault]
            return schema(point_0=[dict(judgment=lead, qualification=value)])

    args = Client(), result, {0:patch, 1:sibling}, {0:['Explain the condition.'], 1:[]}, blocks
    if fault == 'fits':
        amended = fit_decisions(*args, prior_review_questions={0:[['Check timing.']]})
        assert amended[0] == patch.model_copy(update={'judgment':lead + ' ' + condition})
        assert amended[1].judgment == foreign
    else:
        with pytest.raises(ValueError, match='No complete condensed decision'):
            fit_decisions(*args, prior_review_questions={0:[['Check timing.']]})
    assert len(calls) == 2
    audit = json.loads(result.validation_warnings[0].message)
    assert [row['text'] for row in audit['rejected']] == oversized
    assert audit['semantic_approval'] is False


@pytest.mark.parametrize('selected,second,valid', [('basis_1','',True), ('basis_2','b',True),
                                                  ('basis_3','',False), ('basis_1','missing',False)])
def test_chart_basis_revision_can_only_use_observations_actually_plotted(selected, second, valid):
    from adaptive_document_agent.agent.brief_plotted_basis import PlottedDecision,plotted_bases
    exhibits={'a':{'rows':[dict(measure='Bookings',plotted=True),dict(measure='Bookings',plotted=True),
                           dict(measure='Forecast',plotted=False)]},'b':{'rows':[dict(measure='Costs',plotted=True)]}}
    choices=plotted_bases(exhibits)
    assert list(choices.values()) == [dict(exhibit_id='a',measure='Bookings'),dict(exhibit_id='b',measure='Costs')]
    draft=PlottedDecision(basis_id=selected,heading='Assess the trend',predicate='warrant a closer look',
                          qualification='The forecast remains conditional.',supporting_exhibit_id=second,
                          source_block_ids=['p1_b1'])
    if not valid:
        with pytest.raises(ValueError):
            draft.proposal(choices,exhibits)
    else:
        point=draft.proposal(choices,exhibits)
        assert point.exhibit_ids == [choices[selected]['exhibit_id']]
        assert point.judgment == choices[selected]['measure']+' warrant a closer look. The forecast remains conditional.'
        assert point.source_block_ids==['p1_b1']


@pytest.mark.parametrize('fault', ['short_year', 'foreign', 'all_invalid'])
def test_condensing_decisions_validates_each_alternative_with_its_own_passages(fault):
    import json
    from adaptive_document_agent.agent.brief_decision_compression import fit_decisions
    from adaptive_document_agent.agent.linked_decision_brief import ProposedPoint
    from tests.test_compact_summary_v111 import fixture
    result, _, _ = fixture(2)
    page = result.document.pages[0]
    proof = 'In 2024, staff needed training before scheduling.'
    other = 'Training covers 24 staff.'
    page.text = proof + '\n' + other
    blocks = {name:dict(page=page.page_number, text=value) for name,value in [('a',proof),('b',other)]}
    patch = ProposedPoint(heading='Scheduling', judgment=proof * 11, exhibit_ids=['training'], source_block_ids=['a'])
    kept = ProposedPoint(heading='Training', judgment=other, exhibit_ids=['training'], source_block_ids=['b'])
    bad = 'In FY24, staff needed training before scheduling.' if fault == 'short_year' else other
    calls = []
    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            calls.append(schema.__name__)
            assert list(schema.model_fields) == ['point_0']
            if len(calls) == 1:
                assert other not in messages[-1]['content']
            return schema(point_0=[bad, proof] if fault == 'short_year' or
                          (fault == 'foreign' and len(calls) == 2) else [bad])
    args = Client(), result, {0:patch,1:kept}, {0:['Confirm timing.']}, blocks
    if fault == 'all_invalid':
        with pytest.raises(ValueError, match='unsupported numeric'):
            fit_decisions(*args)
    else:
        amended = fit_decisions(*args)
        assert amended[0].judgment == proof and amended[0].source_block_ids == ['a']
        assert amended[1] is kept and patch.judgment == proof * 11
    assert len(calls) == (1 if fault == 'short_year' else 2)
    first = json.loads(result.validation_warnings[0].message)
    assert first['rejected'][0]['text'] == bad and first['semantic_approval'] is False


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


def test_review_sees_the_same_independent_passage_links_as_the_rendered_evidence():
    from adaptive_document_agent.agent.linked_decision_brief import _review_packet
    from adaptive_document_agent.services.presentation_decision_links import _basis
    source = {1:'Orders were received.', 2:'Cash is restricted.', 3:'Orders may be cancelled.'}
    blocks = {f'p{page}_b1':dict(page=page, text=text) for page,text in source.items()}
    exhibits = {'orders':dict(title='Orders', rows=[], pdf_pages=[1]),
                'cash':dict(title='Cash', rows=[], pdf_pages=[2])}
    draft = DecisionDraft(title='Assessment', points=[
        dict(heading='Order visibility', judgment='Orders remain subject to cancellation.',
             source_block_ids=['p1_b1','p3_b1','p3_b1'], exhibit_ids=['orders']),
        dict(heading='Liquidity', judgment='Available cash depends on the restrictions.',
             source_block_ids=['p2_b1'], exhibit_ids=['cash'])])
    brief = _bind(draft, exhibits, blocks, 3)
    packet = dict(original_blocks=blocks, exhibits=exhibits, exhibit_source_ids={'orders':['p1_b1']})
    visible = _review_packet(packet, draft, brief)
    assert 'exhibit_source_ids' not in visible and 'exhibit_source_ids' in packet
    assert visible['reader_links'] == [
        dict(point=0, chart_links=['orders'], evidence_link_blocks_and_pdf_pages={'p1_b1':1,'p3_b1':3}),
        dict(point=1, chart_links=['cash'], evidence_link_blocks_and_pdf_pages={'p2_b1':2})]
    for item, links in zip(brief.items, visible['reader_links']):
        body = _basis(item, exhibits, source)
        for key, block in blocks.items():
            assert (block['text'] in body) == (key in links['evidence_link_blocks_and_pdf_pages'])
    brief.items[0].evidence[1].text = 'Orders cannot be cancelled.'
    with pytest.raises(ValueError, match='differs from the bound original'):
        _review_packet(packet, draft, brief)


def test_chart_and_source_basis_preserve_distinct_period_roles():
    from adaptive_document_agent.agent.linked_decision_brief import _review_packet
    from adaptive_document_agent.services.presentation_decision_links import _basis
    source = {1:'Annual fees grew. Quarterly fees fell.', 2:'Cash is restricted.'}
    blocks = {str(k):dict(page=k, text=v) for k,v in source.items()}
    rows = [dict(measure='Fees', period=period, value=value, unit='USD', currency='USD',
                 scale=1, assurance='unknown', pdf_pages=[1], plotted=plotted)
            for period, value, plotted in [('FY2024','250',True),('3M2025','24',False)]]
    charts = {'fees':dict(title='Annual fees', rows=rows, pdf_pages=[1]), 'cash':dict(pdf_pages=[2])}
    draft = DecisionDraft(title='Assessment', points=[
        dict(heading='Fees', judgment='Annual growth faces a quarterly setback.',
             source_block_ids=['1'], exhibit_ids=['fees']),
        dict(heading='Cash', judgment='Reassess restrictions before spending.',
             source_block_ids=['2'], exhibit_ids=['cash'])])
    brief = _bind(draft, charts, blocks, 3)
    packet = _review_packet(dict(original_blocks=blocks, exhibits=charts), draft, brief)
    basis = _basis(brief.items[0], charts, source)
    assert packet['exhibits']['fees']['rows'][1]['plotted'] is False
    assert 'supporting observation' in next(line for line in basis.splitlines() if '3M2025' in line)
    assert 'supporting observation' not in next(line for line in basis.splitlines() if 'FY2024' in line)
    assert source[1] in basis and source[2] not in basis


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
