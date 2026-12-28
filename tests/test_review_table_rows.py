"""A proposed source addition must stay on its cited page, row and period."""
from types import SimpleNamespace as Obj

import pytest

from adaptive_document_agent.agent.review_source_notes import render_source_note
from adaptive_document_agent.agent.review_table_rows import requested_table_notes, table_note_choices
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.models import DocumentPage
from tests.test_source_header_scope_v141 import analytical, literal


def _case():
    headers = [['', 'Years ended 31 December', '', 'Six months ended 30 June', ''],
               ['', '2022', '2023', '2023', '2024'], ['', *['USD’000']*4]]
    header_lines = ['Years ended 31 December Six months ended 30 June',
                    '2022 2023 2023 2024', 'USD’000 USD’000 USD’000 USD’000']
    tables, observations, text = [], [], []
    for n, (title, label) in enumerate([('Payments by region', 'Payments to local suppliers'),
                                         ('These amounts include:', 'Other payments')]):
        raw = [[label, '(105)', '(210)', '(135)', '–'], ['Rebates', '72', '20', '57', '42']]
        lines = [title, *header_lines] if n == 0 else header_lines
        src = literal(headers, raw, spans=[(0,1,2),(0,3,4)], lines=lines)
        src.table_id = f'schedule-{n}'
        src.raw_body_lines = [label.split()[0], ' '.join(label.split()[1:] + raw[0][1:]),
                              ' '.join(raw[1])]
        text.extend([title, *header_lines, *src.raw_body_lines])
        table = analytical(src)
        tables.append(table)
        observations.extend(ObservationExtractor()._table_observations(table))
    return Obj(document=Obj(pages=[DocumentPage(page_number=1, text='\n'.join(text), tables=tables)]),
               observations=observations)


def test_verified_choices_keep_same_year_intervals_labels_and_dashes_separate():
    result = _case()
    options = table_note_choices(result, {1})
    assert options[0]['cells']['1.0.0.2'][:2] == ['FY2023', '(210)']
    assert options[0]['cells']['1.0.0.3'][:2] == ['6M2023', '(135)']
    assert not table_note_choices(result, {2})
    a, b = requested_table_notes(result, ['1.0.0.3','1.0.0.4','1.1.1.4'], {1})
    assert a.sentence == 'Payments by region' and b.sentence == 'These amounts include:'
    txt, ids = render_source_note(a, result, {1})
    assert '(USD 135 thousand)' in txt and '6M2023' in txt and '6M2024' in txt
    assert '“–” (as printed)' in txt and '0 thousand' not in txt
    o, = [o for o in result.observations if o.id in ids]
    assert o.raw_value == '(135)' and o.table_id == 'schedule-0'
    assert 'USD 42 thousand' in render_source_note(b, result, {1})[0]
    with pytest.raises(ValueError):
        render_source_note(a, result, {2})


@pytest.mark.parametrize('refs', [
    ['1.0.0.4'], ['1.0.0.4','1.1.0.3'], ['1.0.0.3','1.0.0.3'], ['1.0.0.3','1.2.0.2'],
    ['1.0.0.4','1.0.1.2'], ['2.0.0.3'], ['1.0.0.0']])
def test_unbound_or_duplicate_keys_do_not_supply_a_number_or_turn_a_dash_into_zero(refs):
    assert requested_table_notes(_case(), refs, {1}) == []


@pytest.mark.parametrize('mutation', [
    'raw', 'source', 'caption', 'year', 'scale', 'alignment', 'label', 'sign', 'scope', 'id',
    'page', 'repeated', 'unverified', 'period', 'dash', 'evidence', 'duplicate', 'header'])
def test_rebuild_every_coordinate_from_the_saved_source(mutation):
    result = _case()
    note, = requested_table_notes(result, ['1.0.0.3', '1.0.0.4'], {1})
    page = result.document.pages[0]
    table = page.tables[0]
    obs = next(o for o in result.observations if o.raw_value == '(135)')
    if mutation == 'raw':
        table.raw_cells[0][3] = '(136)'
    if mutation == 'source':
        page.text = page.text.replace('(135)', '(103)')
    if mutation == 'caption':
        note.sentence = 'Payments by supplier'
    if mutation == 'year':
        note.cells[0].period = '2023'
    if mutation == 'scale':
        table.column_scales[3] = 1
    if mutation == 'alignment':
        table.rows[0].alignment_status = 'ambiguous'
    if mutation == 'label':
        note.cells[0].row_label = 'Other payments'
    if mutation == 'sign':
        note.cells[0].raw_value = '135'
    if mutation == 'scope':
        note.sentence = 'These amounts include:'
    if mutation == 'id':
        obs.row_id = 1
    if mutation == 'page':
        table.rows[0].page = 2
    if mutation == 'repeated':
        page.text += '\n' + page.text
    if mutation == 'unverified':
        table.source_layout_status = 'unchecked'
    if mutation == 'period':
        table.column_periods[3] = 'FY2023'
    if mutation == 'dash':
        note.cells[1].raw_value = '0'
    if mutation == 'evidence':
        obs.evidence[0].text = '(102)'
    if mutation == 'duplicate':
        result.observations.append(obs)
    if mutation == 'header':
        table.raw_header_lines[2] = '2023 2024 2024 2025'
    with pytest.raises(ValueError):
        render_source_note(note, result, {1})
