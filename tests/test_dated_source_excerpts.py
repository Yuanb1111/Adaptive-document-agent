"""Independent statements with shared wording cannot inherit each other's changes."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_physical_row import _literal_line
from adaptive_document_agent.agent.exhibit_quotations import checked_quotations, dated_explanation, sentence_menu
from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote, render_source_note
from tests.test_exhibit_causality import resolved
from tests.test_exhibit_graph import branch
from tests.test_exhibit_ratio_levels import comparison, PAIR


FIRST = ('Our reserve ratio decreased from 1.8 as of June 30, 2018 to 1.2 as of June 30, 2019.\n'
         'The decrease was primarily due to a reduction in local donations.')
NEXT = ('Our reserve ratio further decreased to 1.1 as of June 30, 2020. '
        'The decrease was due to higher short-term obligations.')
WHOLE = FIRST + ' ' + NEXT


def test_adjacent_disclosures_with_identical_reasons_survive_as_separate_complete_originals():
    other = WHOLE.replace('reserve ratio', 'asset ratio').replace('1.1', '1.0')
    text = WHOLE + '\n\n' + other
    source = ExhibitPassages([dict(page=1, text=text)])
    options = sentence_menu(source, {k:v.text for k,v in source.items()})
    assert [q.text for q in options.values()] == [WHOLE, other]
    page = SimpleNamespace(page_number=1, text=text, tables=[])
    result = SimpleNamespace(document=SimpleNamespace(pages=[page]))
    plan = SimpleNamespace(drivers=[], citations=lambda: [])
    for q in options.values():
        checked_quotations([q], plan, source, [page])
        assert text[q.start:q.end] == q.text
        caption, ids = render_source_note(ReviewSourceNote(**q.note()), result, {1})
        assert caption == 'The source states, “' + ' '.join(q.text.split()) + '”'
        assert not ids
        with pytest.raises(ValueError):
            checked_quotations([q.model_copy(update={'end': q.end-1})], plan, source, [page])


@pytest.mark.parametrize('source,quote', [
    (WHOLE, FIRST), (WHOLE, NEXT), (WHOLE, WHOLE.replace('1.8', '1.6')), (NEXT, NEXT),
    (WHOLE + '\n\n' + WHOLE, WHOLE), (FIRST + '\n\n' + NEXT, WHOLE),
    (FIRST + '\n\nHowever, there was a limit.', FIRST),
    (FIRST + ' ' + NEXT.replace('reserve', 'other'), FIRST + ' ' + NEXT.replace('reserve', 'other')),
    (FIRST.replace('The decrease', 'The increase'), FIRST.replace('The decrease', 'The increase')),
    (FIRST + ' This was partly offset by refunds.', FIRST),
])
def test_no_orphan_qualification_invented_level_ambiguous_owner_or_incomplete_pair(source, quote):
    assert dated_explanation(source, quote) is None
    page = SimpleNamespace(page_number=1, text=source, tables=[])
    with pytest.raises(ValueError):
        render_source_note(ReviewSourceNote(page=1, sentence=quote),
                           SimpleNamespace(document=SimpleNamespace(pages=[page])), {1})


@pytest.mark.parametrize('alteration', ['', 'value', 'date', 'unit', 'row', 'order'])
def test_resumed_bare_decimal_comparison_requires_its_own_two_original_levels(alteration):
    _, catalog, evidence, plan, copy = comparison()
    event = 'Our reserve ratio ' + PAIR + '.'
    if alteration == 'value':
        event = event.replace('1.2', '1.1')
    if alteration == 'date':
        event = event.replace('2019', '2020')
    if alteration == 'unit':
        event = event.replace('1.2', '1.2%')
    if alteration == 'row':
        cell = next(o for o in evidence.observations.values() if o.period == '2019-06-30')
        cell.row_id += 1
    if alteration == 'order':
        event = event.replace('1.8', '2.9').replace('1.2', '1.8').replace('2.9', '1.2')
    link = 'The decrease was primarily due to'
    text = event + ' ' + link + ' local donations.'
    plan['drivers'][0]['movement'].update(evidence=text, anchor='local donations',
        graph=dict(event=event, selected=1, branches=[branch(1, 0, 'contributes', link, 'local donations')]))
    case = ExhibitPassages([dict(page=1, text=text)]), catalog, evidence, plan, copy
    if alteration:
        with pytest.raises(ValueError):
            resolved(case)
    else:
        assert [level.raw for level in resolved(case).levels] == ['1.8', '1.2']


@pytest.mark.parametrize('fault', ['', 'marker', 'page', 'body', 'duplicate', 'inline', 'missing'])
def test_dot_leader_preserves_footnote_marker_and_full_ordered_row(fault):
    row = 'Reserve ratio(2)  . . . . . .   1.8    1.2   1.1'
    printed = ['Reserve ratio(2)', '1.8', '1.2', '1.1']
    page, table = SimpleNamespace(text=row), SimpleNamespace(raw_body_lines=[row])
    if fault == 'marker':
        printed[0] = 'Reserve ratio(1)'
    if fault == 'page':
        page.text = row.replace('1.2', '1.5')
    if fault == 'body':
        table.raw_body_lines = [row.replace('1.1', '1.5')]
    if fault == 'duplicate':
        page.text += '\n' + ' '.join(printed)
    if fault == 'inline':
        page.text = row.replace('1.8', '1.8 . . .')
    if fault == 'missing':
        table.raw_body_lines = []
    assert _literal_line(page, table, printed) is (not fault)
