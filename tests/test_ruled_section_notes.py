"""A printed subsection and the row it introduces can wrap independently."""
from types import SimpleNamespace as Obj

import pytest

from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote, render_source_note
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.ruled_source_tables import _wrapped_section_ends
from adaptive_document_agent.models import DocumentPage
from tests.test_printed_reporting_periods import _line
from tests.test_source_header_scope_v141 import analytical, literal


def test_wrapped_colon_continuation_is_not_a_new_parent_metric():
    first = _line(80, [(12, 'Items separately classified as profit or')])
    tail = _line(90, [(20, 'loss:')])
    rows = [(['Other adjustments', '', ''], _line(70, [(12, 'Other adjustments')])),
            (['Items separately classified as profit or', '', ''], first),
            (['loss:', '', ''], tail)]
    merged = _wrapped_section_ends(rows)
    assert [r[0] for r, line in merged] == ['Other adjustments', 'Items separately classified as profit or loss:']
    assert rows[1][0][0].endswith(' or')
    for text, x, y in [('Loss:', 20, 90), ('loss:', 12, 90), ('loss:', 20, 111)]:
        trial = [rows[1], ([text, '', ''], _line(y, [(x, text)]))]
        assert _wrapped_section_ends(trial) == trial


def _section_case():
    heading = 'Items separately classified as profit or loss:'
    measure = 'Adjustments on conversion of overseas contracts'
    raw = [['Prior item', '14', '42'], ['Other adjustments, excluding fees', '', ''],
           [heading, '', ''], [measure, '8', '(1,825)'], ['Other adjustments', '8', '(1,825)']]
    headers = [['', 'Years ended 31 March', ''], ['', '2023', '2024'], ['', 'USD’000', 'USD’000']]
    source = literal(headers, raw, spans=[(0, 1, 2)])
    source.raw_body_lines = ['Prior item 14 42', 'Other adjustments, excluding fees',
        'Items separately classified as profit or', 'loss:', 'Adjustments on conversion of',
        'overseas contracts 8 (1,825)', 'Other adjustments 8 (1,825)']
    table = analytical(source)
    page = DocumentPage(page_number=1, text='\n'.join(['Years ended 31 March', '2023 2024',
        'USD’000 USD’000', *source.raw_body_lines]), tables=[table])
    observations = ObservationExtractor()._table_observations(table)
    result = Obj(document=Obj(pages=[page]), observations=observations)
    note = ReviewSourceNote(page=1, sentence=heading,
        cells=[dict(row_label=measure, period='FY2024', raw_value='(1,825)')])
    return page, table, result, note


def test_wrapped_section_evidence_keeps_signed_cell_scale_period_and_identity():
    page, table, result, note = _section_case()
    text, ids = render_source_note(note, result, {1})
    assert '(USD 1,825 thousand)' in text and 'FY2024' in text
    child, = [o for o in result.observations if o.id in ids]
    assert child.row_id == 3 and child.metric_original == table.rows[3].cells[0]
    assert child.parent_section.endswith(note.sentence.rstrip(':'))
    assert all(o.parent_section is None for o in result.observations if o.row_id == 4)


@pytest.mark.parametrize('missing', [None, ''])
def test_blank_label_does_not_start_a_subsection_or_rename_the_following_row(missing):
    _, table, _, _ = _section_case()
    table.rows[2].cells[0] = missing
    from adaptive_document_agent.extraction.comparison_context import nested_section_rows
    assert not nested_section_rows(table)
    rows = ObservationExtractor()._table_observations(table)
    assert any(o.raw_value == '(1,825)' and o.row_id == 3 for o in rows)


@pytest.mark.parametrize('change', ['subtotal', 'period', 'sign', 'suffix', 'duplicate', 'order', 'raw', 'scale'])
def test_subsection_does_not_authorize_an_amended_or_neighboring_row(change):
    page, table, result, note = _section_case()
    if change == 'subtotal':
        note.cells[0].row_label = 'Other adjustments'
    if change == 'period':
        note.cells[0].period = 'FY2023'
    if change == 'sign':
        note.cells[0].raw_value = '1,825'
    if change == 'suffix':
        note.sentence = 'classified as profit or loss:'
    if change == 'duplicate':
        page.text += '\n' + note.sentence
    if change == 'order':
        page.text = page.text.replace('loss:\n', 'loss:\nAnother heading\n')
    if change == 'raw':
        table.raw_body_lines[5] = 'overseas contracts 7 (1,825)'
    if change == 'scale':
        table.column_scales[2] = 1
    with pytest.raises(ValueError):
        render_source_note(note, result, {1})
