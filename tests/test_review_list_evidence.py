"""A literal correction must retain subject, source scope, all list items and original pages."""
from copy import deepcopy
from types import SimpleNamespace as Obj

import pytest

from adaptive_document_agent.agent.review_list_evidence import expand_request
from adaptive_document_agent.agent.review_note_order import reviewed_replacement, requested_note_visible
from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote, render_source_note


LEAD = 'We expect deliveries to resume based on the following:'
ITEMS = ['• Stable traffic. The roads are open;', '• two drivers available; and', '• an extra depot nearby.']


def sample():
    return Obj(document=Obj(pages=[
        Obj(page_number=7, text='Operations\n\nDemand rose. ' + LEAD + '\n\n' +
            '\n\n'.join(ITEMS[:2]) + '\n\n– 4 –', tables=[]),
        Obj(page_number=8, text='Operations\n\n' + ITEMS[-1] + '\n\nStaffing\n\nSales declined.', tables=[])]))


@pytest.mark.parametrize('new', [True, False])
def test_direct_lead_and_precise_follow_up_bind_the_complete_list(new):
    result = sample()
    lead = ReviewSourceNote(page=7, sentence=LEAD)
    request = lead if new else ReviewSourceNote(page=7, sentence='The roads are open;')
    existing = [] if new else [lead.model_dump(exclude_none=True)]
    idx, data, proofs = expand_request(result, request, existing, 0)
    assert idx == (None if new else 0)
    assert [(p.page,p.text) for p in proofs] == [(8, ITEMS[2])]
    assert requested_note_visible(request, [data], [])
    note = ReviewSourceNote.model_validate(data)
    assert note.sentence == ' '.join([LEAD, *ITEMS])
    text, ids = render_source_note(note, result, {7, 8})
    assert not ids and text == f'The source states, “{note.sentence}”'
    with pytest.raises(ValueError):
        render_source_note(note, result, {7})
    for wrong in (note.sentence.replace(ITEMS[1]+' ', ''), note.sentence.replace('open', 'closed')):
        with pytest.raises(ValueError):
            render_source_note(note.model_copy(update={'sentence':wrong}), result, {7, 8})


@pytest.mark.parametrize('fault', ['header', 'boundary', 'missing', 'incomplete', 'foreign', 'too_long'])
def test_ambiguous_list_does_not_supply_new_evidence(fault):
    result = sample()
    first, last = result.document.pages
    note = ReviewSourceNote(page=7, sentence=LEAD)
    if fault == 'header':
        last.text = last.text.replace('Operations', 'Costs')
    elif fault == 'boundary':
        first.text = first.text.replace('– 4 –','An intervening paragraph.')
    elif fault == 'missing':
        last.page_number = 9
    elif fault == 'incomplete':
        last.text = last.text.replace('nearby.', 'nearby;')
    elif fault == 'foreign':
        note.sentence = 'A different assertion from this report:'
    elif fault == 'too_long':
        last.text = last.text.replace('nearby.', 'nearby ' * 340 + '.')
    assert expand_request(result, note, [], 0) is None


def test_single_page_list_needs_no_other_page_and_cannot_borrow_a_fragment():
    result = sample()
    result.document.pages[0].text = 'Records\n\n' + LEAD + '\n\n' + '\n\n'.join(ITEMS)
    lead = ReviewSourceNote(page=7, sentence=LEAD)
    _, data, proof = expand_request(result, lead, [], 0)
    assert proof == []
    assert ITEMS[2] in render_source_note(ReviewSourceNote.model_validate(data), result, {7})[0]
    for bad in ['roads are open;', 'The roads are open.', 'The roads are blocked;']:
        assert expand_request(result, ReviewSourceNote(page=7, sentence=bad), [lead.model_dump()], 0) is None


@pytest.mark.parametrize('fault', [None,'clipped','twice','author','protected','cells','same'])
def test_correct_misattributed_quotation_only_on_unique_exact_review_instruction(fault):
    wrong = dict(page=2, sentence='A different group had no data.', cells=[])
    right = dict(page=3, sentence='Only the northern district reported results.', cells=[])
    shown = 'The source states, “' + wrong['sentence'] + '”'
    note = ReviewSourceNote(**right, replaces=shown)
    before = [wrong, right]
    display = [shown]
    if fault == 'clipped':
        note.replaces = wrong['sentence']
    elif fault == 'twice':
        display.append(shown)
    elif fault == 'protected':
        wrong['replaces'] = 'A previous instruction.'
    elif fault == 'cells':
        wrong['cells'] = [{'row_label':'Units','raw_value':'42','period':'FY2020'}]
    elif fault == 'same':
        note.sentence = wrong['sentence']
    copy = deepcopy(before)
    new = reviewed_replacement(note, before, int(fault == 'author'), display)
    assert copy == before
    if fault:
        assert new is None
    else:
        assert new == [right]
        assert requested_note_visible(note, new, [])
        assert not requested_note_visible(note, new, display)
