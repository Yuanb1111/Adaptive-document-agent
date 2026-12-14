"""Reflow preserves complete paragraphs and reuses only bound group alternatives."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.summary_layout_resume import pending_group_layout, reflow_group_draft
from adaptive_document_agent.agent.introduction_audience import select_introduction_audience
from adaptive_document_agent.agent.compact_summary import compact_input, expand_compact, SummarySynthesisDraft
from adaptive_document_agent.agent.summary_theme_layout import fit_split_paragraphs
from adaptive_document_agent.models.summary_display import SummaryDisplay
from adaptive_document_agent.services.presentation_brief import BriefItem
from adaptive_document_agent.services.summary_visual_layout import render_structured_profile_group
from tests.test_compact_summary_v111 import fixture
from tests.test_introduction_scope_revision import ScopeClient
from tests.test_presentation_brief import blank_deck


@pytest.mark.parametrize('fit, explicit_break', [(True, False), (True, True), (False, False)])
def test_plain_pair_uses_full_size_copy_and_respects_breaks(fit, explicit_break):
    text = ('The provider supports product testing. Service terms require routine checks. ' * 7).strip()
    breaks = ['The provider supports product testing.'] if explicit_break else []
    display = SummaryDisplay(layout='paragraphs', fit_body=fit, break_after=breaks)
    items = [BriefItem(title, text, [i], display=display) for i, title in enumerate(['Services', 'Checks'], 2)]
    deck = blank_deck()
    slide = render_structured_profile_group(deck, 'Support', items)
    if explicit_break or not fit:
        assert slide is None and len(deck.slides) == 0
        return
    left, right = [shape for shape in slide.shapes if shape.name == 'brief:body']
    assert left.text == right.text == text
    assert left.left + left.width <= right.left
    assert slide.notes_slide.notes_text_frame.text.count(text) == 2
    for shape in (left, right):
        assert shape.text_frame.paragraphs[0].font.size.pt == 16
        assert (shape.top + shape.height) / 914400 < deck.slide_height.inches - .82


def test_fresh_overflow_also_fits_complete_pair_without_mutating_author_copy():
    _, review, _ = fixture(2)
    review.max_intro_slides = 1
    _, catalog = compact_input(review)
    items = [dict(label=label, text=' '.join([part.source_text.strip()] * 7), fact_ids=[f'f{i}'])
             for i, (label, part) in enumerate(zip(['Scheduling', 'Training'], review.parts))]
    draft = SummarySynthesisDraft(pages=[dict(title='Service', placement='body', items=items)])
    original = draft.model_dump()
    pages = expand_compact(draft, catalog, review)
    assert len(pages) == 2
    revised, fitted = fit_split_paragraphs(draft, pages, catalog, review, expand_compact)
    assert draft.model_dump() == original
    assert len(fitted) == 1 and all(it.display.fit_body for it in revised.pages[0].items)
    assert [it.text for it in fitted[0].items] == [it['text'] for it in items]
    assert [it.part_ids for it in fitted[0].items] == [['part-0'], ['part-1']]


@pytest.mark.parametrize('change', [None, 'title', 'fact', 'budget', 'unrecorded'])
def test_reflow_only_replaces_group_that_still_overflows(change):
    result, review, _ = fixture(2)
    review.max_intro_slides = 2
    pages = [dict(title='Team ' + name, placement='body', items=[
        dict(label='Service', text=part.source_text.strip(), fact_ids=[f'f{i}'])])
        for i, (name, part) in enumerate(zip(['AA', 'AB'], review.parts))]
    before = dict(pages=pages)
    after = deepcopy(before)
    pages[0]['items'][0]['text'] = (review.parts[0].source_text.strip() + ' ') * 30
    after['pages'][1]['items'][0]['text'] = 'Team AB supports scheduling after staff training.'
    edits = [{'index': 0}, {'index': 1}]
    if change == 'title':
        after['pages'][0]['title'] = 'Other'
    elif change == 'fact':
        after['pages'][0]['items'][0]['fact_ids'] = ['f1']
    elif change == 'budget':
        review.max_intro_slides = 1
    elif change == 'unrecorded':
        edits.pop()
    review.plan_audits = [dict(draft=before, layout_attempts=[
        dict(draft=before, group_compressions=edits), dict(draft=after)])]
    candidate = reflow_group_draft(review, result)
    if change:
        assert candidate is None
    else:
        assert [p.items[0].text for p in candidate.pages] == [p.source_text.strip() for p in review.parts]
        assert len(pages[0]['items'][0]['text']) > 2000


def test_layout_retry_requires_bound_selection_and_no_semantic_verdict():
    result, review, _ = fixture(8)
    review.max_intro_slides = 1
    select_introduction_audience(ScopeClient(), result, review)
    review.status = 'incomplete'
    attempt = dict(status='overflow', draft={'pages': []})
    audit = dict(errors=['Summary layout repair exhausted: Body budget exceeded'],
                 layout_attempts=[dict(attempt, single_group_compression={'index': 0}), attempt])
    review.plan_audits.append(audit)
    assert pending_group_layout(review)
    audit['compact_semantic_review'] = {'accepted': False}
    assert not pending_group_layout(review)
    audit.pop('compact_semantic_review')
    review.audience_part_ids = ['part-0']
    with pytest.raises(ValueError, match='audience selection'):
        pending_group_layout(review)
