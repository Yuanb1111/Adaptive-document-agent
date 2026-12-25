"""Review order and replacement guards are independent of financial vocabulary."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.review_note_order import covered_replacement, source_order
from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote


def test_source_order_keeps_authored_and_other_page_slots():
    notes = [dict(page=1, sentence=t) for t in ('Close.', 'This was offset.', 'Base changed.')]
    notes += [dict(page=2, sentence='Elsewhere.'), dict(page=1, sentence='Opening.')]
    pages = {1:'Opening. Base\nchanged. This was offset. Close.', 2:'Elsewhere.'}
    expected = [notes[i] for i in (0,2,1,3,4)]
    assert source_order(notes, 1, pages) == expected
    assert source_order(expected, 1, pages) == expected
    assert source_order(notes, 1, {**pages, 1:pages[1] + ' Base changed.'}) == notes
    notes[1]['replaces'] = 'Other text.'
    assert source_order(notes, 1, pages) == notes


@pytest.mark.parametrize('fault', [None,'page','clipped','duplicate','missing','target','new_cell','protected'])
def test_only_explicit_reviewer_replacement_with_full_prior_table_disclosure(fault):
    table = dict(page=9, sentence='The table covers fiscal and interim periods:',
                 cells=[dict(row_label='Orders',period='FY2020',raw_value='12')])
    existing = [dict(page=1, sentence='The scope is\nannual.'), deepcopy(table)]
    note = ReviewSourceNote(page=9, sentence=table['sentence'], replaces='The source states, “The scope is annual.”')
    if fault == 'page': note.page += 1
    if fault == 'clipped': note.replaces = 'The scope is annual.'
    if fault == 'duplicate': existing.append(deepcopy(table))
    if fault == 'missing': existing.pop()
    if fault == 'target': note.sentence = 'The table covers interim periods:'
    if fault == 'new_cell':
        note = ReviewSourceNote(**dict(table, replaces=note.replaces))
        note.cells[0].raw_value = 'different'
    if fault == 'protected': existing[0]['cells'] = table['cells']
    previous = deepcopy(existing)
    assert covered_replacement(note, existing, 1) == (None if fault else 0)
    assert existing == previous
