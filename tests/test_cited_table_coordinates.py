from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.cited_table_coordinates import context_calendar_dates, cited_row_label
from adaptive_document_agent.agent.review_source_notes import render_source_note
from tests.test_review_source_notes import note_data


@pytest.mark.parametrize('fault', [None, 'year', 'date', 'proof', 'ambiguous', 'foreign', 'row'])
def test_multiline_dates_need_the_cited_years_and_row_in_one_table(fault):
    header = 'As of\nAs of June 30,\nMarch 31,\n2023 2024 2025'
    line = 'Increase in deposits . . . (24) (30) (22)'
    row = NS(alignment_status='resolved', cells=['Increase in deposits', '(24)', '(30)', '(22)'])
    table = NS(raw_header_lines=header.splitlines(), rows=[row],
               column_periods=[None, '2023-06-30', '2024-06-30', '2025-03-31'])
    original = NS(page_number=1, text=header + '\n' + line, tables=[table])
    quotes = [NS(page=1, text=header), NS(page=1, text=line)]
    page = NS(source_context=[NS(proof_quotes=quotes)], all_context_evidence=quotes)
    if fault == 'year':
        table.column_periods[-1] = '2027-03-31'
    if fault == 'date':
        table.column_periods[-1] = '2025-04-30'
    if fault == 'proof':
        page.source_context[0].proof_quotes = quotes[:1]
    if fault == 'ambiguous':
        original.tables.append(table)
    if fault == 'row':
        row.cells[1] = '24'
    if fault == 'foreign':
        quotes[1].page = 2
    expected = set() if fault else set(table.column_periods[1:])
    assert context_calendar_dates(page, [original]) == expected
    assert not context_calendar_dates(page, [original], allowed={3})
    assert not cited_row_label('Increase in deposits', quotes[:1], [original])
    assert not cited_row_label('Decrease in deposits', quotes, [original])
    assert cited_row_label('Increase in deposits', quotes, [original]) == (fault not in {'row', 'foreign'})


@pytest.mark.parametrize('fault', [None, 'section', 'year', 'amount', 'sentence'])
def test_cited_section_and_dated_column_survive_note_rendering(fault):
    result, note = note_data()
    source = result.document.pages[0]
    table = source.tables[0]
    note.sentence = note.sentence[:-1] + ':'
    table.raw_header_lines = ['As of June 30, 2024', 'Old balances:']
    table.raw_body_lines = ['Over one year 12']
    table.column_audit_statuses = ['unknown', 'unaudited']
    source.text = '\n'.join([note.sentence, *table.raw_header_lines, *table.raw_body_lines])
    cell = note.cells[0]
    cell.row_label = 'Old balances — Over one year'
    cell.period = 'As of June 30, 2024'
    if fault == 'section':
        cell.row_label = 'New balances — Over one year'
        result.observations[0].dimensions = {}
    if fault == 'year':
        cell.period = 'As of June 30, 2025'
    if fault == 'amount':
        cell.raw_value = '42'
    if fault == 'sentence':
        note.cells = []
    if fault:
        with pytest.raises(ValueError):
            render_source_note(note, result, {2})
    else:
        text, ids = render_source_note(note, result, {2})
        assert ids == {'a'} and cell.row_label in text and '2024, unaudited' in text


@pytest.mark.parametrize('change', [None, 'text', 'ids', 'binding'])
def test_only_exact_cited_disclosure_isolated_from_direction_checks(monkeypatch, change):
    from adaptive_document_agent.agent.review_source_notes import direction_copy
    from adaptive_document_agent.agent import retained_analysis
    result, note = note_data()
    quote, ids = render_source_note(note, result, {2})
    claim = 'Invoices increased from FY2023 to FY2024.'
    bullet = claim + ' ' + quote
    slide = NS(id='s', insight_ids=['i'], source_pages=[2], bullets=['Intro', bullet],
               bullet_observation_ids=[[], list(ids)])
    context = {'s': NS(reported_paragraphs=[bullet])}
    monkeypatch.setattr(retained_analysis, 'selected_record',
                        lambda _: {'review_source_notes': {'i': [note.model_dump()]}})
    if change == 'text':
        slide.bullets[1] += ' New comparison.'
    elif change == 'ids':
        slide.bullet_observation_ids[1].clear()
    elif change == 'binding':
        context.clear()
    before = list(slide.bullets)
    checked = direction_copy(slide, None, result, checked_context=context)
    assert checked == (before if change else ['Intro', claim])
    assert slide.bullets == before
