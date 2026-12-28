from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_comparison_copy import source_owned_chart_sentences
from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote, render_source_note, with_source_notes
from adaptive_document_agent.services.presentation_labels import source_subtotal_heading
from adaptive_document_agent.models import Observation


def note_data():
    sentence = 'The table shows the age of outstanding invoices, net of allowances.'
    obs = NS(id='a', table_id='T', period='2024-06-30', metric_original='Over one year', raw_value='12',
             value=12000, unit_scale=1000, unit_family='currency', unit='currency', raw_unit='USD in thousands',
             currency='USD', row_id=0, column_id=1, validation_status='valid',
             evidence=[NS(page=2, table_id='T', text='12')])
    table = NS(table_id='T', column_periods=[None, obs.period], column_scales=[None,1000],
               column_currencies=[None,'USD'], rows=[NS(cells=[obs.metric_original,'12'],alignment_status='resolved')])
    page = NS(page_number=2, text='Results\n\n'+sentence+'\n\nUSD in thousands\nOver one year 12', tables=[table])
    note = ReviewSourceNote(page=2, sentence=sentence, cells=[dict(row_label=obs.metric_original,
                                                                   period=obs.period,raw_value='12')])
    return NS(document=NS(pages=[page]), observations=[obs]), note


def test_review_can_quote_an_issuer_list_lead_only_at_an_actual_list_boundary():
    result, _ = note_data()
    page = result.document.pages[0]
    line = 'We expect to meet our needs for the following reasons:'
    note = ReviewSourceNote(page=2, sentence=line)
    raw = 'Resources fell. ' + line.replace('our needs', 'our\nneeds')
    page.text = raw + '\n\n•    Customer commitments increased.'
    text, ids = render_source_note(note, result, {2})
    assert text == f'The source states, “{line}”' and not ids
    for wrong in (raw, raw + ' total cash.', raw + '\n\n2021 2022', page.text + '\n\n' + page.text,
                  page.text.replace('Resources fell. ', 'Subject to financing, ')):
        page.text = wrong
        with pytest.raises(ValueError):
            render_source_note(note, result, {2})


def test_complete_footnote_sentence_under_its_heading_only():
    result, _ = note_data()
    page, = result.document.pages
    note = ReviewSourceNote(page=2, sentence='Unit counts exclude accessories.')
    page.text = 'Notes:\n\n(1)   Unit counts exclude\naccessories. See the definitions.'
    assert render_source_note(note, result, {2}) == (f'The source states, “{note.sentence}”', set())
    for invalid in (page.text.replace('Notes:', 'If appropriate:'), page.text.replace('(1)', '(1) Only if'),
                    page.text + '\n\n' + page.text, page.text.replace('accessories.', 'accessories in one year.')):
        page.text = invalid
        with pytest.raises(ValueError):
            render_source_note(note, result, {2})


@pytest.mark.parametrize('change', [None, 'span', 'denominator', 'measure', 'period', 'value', 'header'])
def test_annotated_share_period_must_agree_with_printed_amount_and_total(change):
    result, note = note_data()
    page, = result.document.pages
    table, = page.tables
    obs, = result.observations
    label = note.cells[0].row_label
    obs.metric_original = label + ' %'
    obs.dimensions, obs.category_dimensions = {}, {}
    obs.column_id, obs.period, obs.value = 2, 'FY2024', 12
    obs.unit, obs.unit_family, obs.raw_unit, obs.currency, obs.unit_scale = 'percent', 'percentage', '%', None, 1
    obs.evidence[0].row_label, obs.evidence[0].column_label = label, 'FY2024 %'
    note.cells[0].period = 'FY2024 (% of total sales)'
    table.headers = ['label', 'Sales', 'FY2024 %']
    table.source_layout_status = 'checked'
    table.column_periods = [None, 'FY2024', 'FY2024']
    table.column_types = ['label', 'amount', 'percentage']
    table.column_scales, table.column_currencies = [None, 1, 1], [None, 'USD', None]
    table.raw_header_lines = ['FY2024', 'Sales %']
    table.raw_header_cells = [['', 'FY2024', ''], ['', 'Sales', '%']]
    table.raw_header_spans = [(0, 1, 2)]
    table.raw_cells = [[label, '24', '12'], ['Total', '200', '100']]
    table.rows = [NS(cells=c, page=2, alignment_status='resolved') for c in table.raw_cells]
    if change == 'span':
        table.raw_header_spans = [(0, 1, 1)]
    if change == 'denominator':
        table.raw_cells[-1][1] = '100'
    if change == 'measure':
        note.cells[0].period = 'FY2024 (% of total expenses)'
    if change == 'period':
        note.cells[0].period = 'FY2025 (% of total sales)'
    if change == 'value':
        table.raw_cells[0][1] = '42'
    if change == 'header':
        table.raw_header_cells[1][1] = 'Expenses'
    table.raw_body_lines = [' '.join(r) for r in table.raw_cells]
    page.text = '\n'.join([note.sentence, *table.raw_header_lines, *table.raw_body_lines])
    if change:
        with pytest.raises(ValueError):
            render_source_note(note, result, {2})
    else:
        text, ids = render_source_note(note, result, {2})
        assert 'Over one year (FY2024): 12%.' in text and ids == {'a'}


def test_cited_table_note_preserves_measurement_and_original_period():
    result, note = note_data()
    text, ids = render_source_note(note,result,{2})
    assert note.sentence in text and 'Over one year (2024-06-30): USD 12 thousand.' in text
    assert ids == {'a'}
    with pytest.raises(ValueError):
        render_source_note(note,result,{1})


@pytest.mark.parametrize('fault', [None, 'label', 'other_parent', 'other_section', 'wrong_key',
                                   'detached', 'column', 'date', 'duplicate', 'raw', 'line', 'sign'])
def test_dated_category_with_an_explicit_section_keeps_the_printed_label(fault):
    result, note = note_data()
    obs, = result.observations
    page, = result.document.pages
    table, = page.tables
    label = 'Provisions due within one year'
    obs.metric_original = obs.parent_section = 'Provisions'
    obs.dimensions = {'category': label}
    obs.category_dimensions = dict(obs.dimensions)
    obs.row_id = 1
    obs.evidence[0].row_label = label
    obs.evidence[0].column_label = 'Closing'
    table.headers = ['Category', 'Closing']
    table.rows = [NS(page=2, cells=['Provisions', None], alignment_status='resolved'),
                  NS(page=2, cells=[label, '12'], alignment_status='resolved')]
    table.raw_cells = [r.cells[:] for r in table.rows]
    table.raw_body_lines = ['Provisions', label + ' 12']
    page.text = note.sentence + '\n\nUSD in thousands\n' + '\n'.join(table.raw_body_lines)
    note.cells[0].row_label = label
    if fault == 'label': note.cells[0].row_label = 'Provisions'
    if fault == 'other_parent': obs.parent_section = 'Payables'
    if fault == 'other_section': table.rows.insert(1, NS(page=2, cells=['Other', None]))
    if fault == 'other_section': obs.row_id = 2
    if fault == 'wrong_key': obs.category_dimensions['category'] = 'Other'
    if fault == 'detached': obs.evidence[0].row_label = 'Other'
    if fault == 'column': obs.evidence[0].column_label = 'Opening'
    if fault == 'date': table.column_periods[1] = '2025-09-30'
    if fault == 'duplicate': page.text += '\n' + table.raw_body_lines[-1]
    if fault == 'raw': table.raw_cells[-1][1] = '21'
    if fault == 'line': table.raw_body_lines[-1] = 'Other 12'
    if fault == 'sign': page.text = page.text.replace(' 12', ' (12)')
    if fault:
        with pytest.raises(ValueError):
            render_source_note(note, result, {2})
    else:
        text, ids = render_source_note(note, result, {2})
        assert ids == {'a'} and label + ' (2024-06-30): USD 12 thousand.' in text


@pytest.mark.parametrize('fault', [None, 'category', 'header', 'column', 'period', 'unit', 'raw', 'value', 'year'])
def test_percentage_cell_needs_its_row_column_units_and_own_year(fault):
    result, note = note_data()
    page = result.document.pages[0]
    table, obs = page.tables[0], result.observations[0]
    category = note.cells[0].row_label
    obs.dimensions = {'category': category}
    obs.category_dimensions = {'category': category}
    obs.metric_original = 'Share of total'
    obs.evidence[0].row_label, obs.evidence[0].column_label = category, obs.metric_original
    obs.unit, obs.unit_family, obs.raw_unit = 'percent', 'percentage', '%'
    obs.value, obs.unit_scale, obs.currency = 12.0, 1, None
    obs.period, obs.period_type, obs.period_basis = 'FY2024', 'fiscal_year', 'FY'
    note.cells[0].period = '2024'
    table.headers = ['label', obs.metric_original]
    table.column_periods[1] = obs.period
    table.column_types = ['label', 'percentage']
    table.column_scales[1], table.column_currencies[1] = 1, None
    table.raw_header_lines = ['2024', 'Share of total (%)']
    page.text = note.sentence + '\n\n2024\nShare of total (%)\nOver one year 12'
    if fault == 'category': obs.category_dimensions['category'] = 'Other'
    if fault == 'header': table.headers[1] = 'Other'
    if fault == 'column': obs.evidence[0].column_label = 'Other'
    if fault == 'period': table.column_periods[1] = '6M2024'
    if fault == 'unit': table.column_types[1] = 'amount'
    if fault == 'raw': table.rows[0].cells[1] = '12.5'
    if fault == 'value': obs.value = 0.12
    if fault == 'year': table.raw_header_lines[0] = '2023'
    if fault:
        with pytest.raises(ValueError):
            render_source_note(note, result, {2})
    else:
        text, ids = render_source_note(note, result, {2})
        assert 'Over one year — Share of total (FY2024): 12%.' in text and ids == {'a'}


@pytest.mark.parametrize('change', ['foreign_sentence','clipped_qualifier','wrong_column','changed_scale',
                                   'changed_currency','changed_cell','ambiguous_table','ambiguous_row','other_subject'])
def test_source_note_requires_one_exact_source_binding(change):
    result, note = note_data()
    page = result.document.pages[0]
    table = page.tables[0]
    if change == 'foreign_sentence': note.sentence = 'The table shows gross outstanding invoices.'
    if change == 'clipped_qualifier': note.sentence = 'outstanding invoices, net of allowances.'
    if change == 'wrong_column': table.column_periods[1] = '2023-06-30'
    if change == 'changed_scale': table.column_scales[1] = 1
    if change == 'changed_currency': table.column_currencies[1] = 'GBP'
    if change == 'changed_cell': table.rows[0].cells[1] = '24'
    if change == 'ambiguous_table': page.tables.append(deepcopy(table))
    if change == 'ambiguous_row': result.observations.append(deepcopy(result.observations[0]))
    if change == 'other_subject': page.text=page.text.replace('USD in thousands','Further discussion. Separate table. USD in thousands')
    with pytest.raises(ValueError):
        render_source_note(note,result,{2})


def test_subtotal_name_uses_only_shared_literal_table_scope():
    a=Observation(id='a',raw_value='12',table_id='T',source_table='Payables',confidence=1,
                  dimensions={'table_context':'Payables'},metric_original='Total current')
    b=deepcopy(a)
    assert source_subtotal_heading('Total current','Total current',[a,b])=='Total current (Payables)'
    b.table_id='U'
    assert source_subtotal_heading('Subtotal','Subtotal',[a,b])=='Subtotal'
    assert source_subtotal_heading('Income','Income',[a])=='Income'


def test_published_reversal_keeps_its_named_measure_and_both_legs():
    text=('The report defines a row, identifying the measure as overdue orders. The series rises from '
          '2022-03-31 to 2023-03-31, then falls through 2024-03-31.')
    driver=NS(description=text,scope='Overdue orders')
    line, = source_owned_chart_sentences([text],[driver])
    assert 'The series for overdue orders falls from 2023-03-31 to 2024-03-31.' in line
    stale=text.replace('2024-03-31','2021-03-31')
    assert source_owned_chart_sentences([stale],[driver])==[stale]


def test_notes_fit_four_source_paragraphs_and_preserve_the_cell_bindings():
    result,note=note_data()
    original=['A supported statement.']*4
    rows=[]
    parts,ids=with_source_notes(original,set(),[note],result,[],result.observations,bullet_rows=rows)
    assert len(parts)==4 and parts[:3]==original[:3] and parts[-1].startswith(original[-1])
    assert rows==[[],[],[],['a']] and ids=={'a'}


def test_replacement_targets_one_whole_reader_sentence():
    result,note=note_data()
    target='The filing reported a decline.'
    note.replaces=target
    parts,ids=with_source_notes(['Earlier explanation. '+target],set(),[note],result,[],result.observations)
    assert parts[0].startswith('Earlier explanation. The source states, “') and target not in parts[0]
    assert ids=={'a'}
    with pytest.raises(ValueError):
        with_source_notes([target,target],set(),[note],result,[],result.observations)
    with pytest.raises(ValueError):
        with_source_notes(['Management said that '+target],set(),[note],result,[],result.observations)


def test_reviewer_replays_replacement_on_reader_copy_and_sends_only_the_disclosures():
    from adaptive_document_agent.agent.reported_source_context import QualifiedSourceCopy
    from adaptive_document_agent.agent.retained_analysis import selection_context
    from adaptive_document_agent.agent.retained_page_sources import planned_source_citations
    from tests.test_retained_source_citations import fixture

    result, _, selection = fixture()
    first = 'Management attributed the change to delivery timing.'
    second = 'The discussion concerns domestic sales only.'
    result.document.pages[0].text += '\n\n' + first + ' ' + second
    decision = selection.decisions[0]
    decision.page.source_context = [QualifiedSourceCopy(
        scope='FY2024', description='describes the sales mix. It attributes the change to timing.',
        quote=dict(page=234, text=first))]
    context = selection_context(result, source_authoring=True)
    notes = [dict(page=234, sentence=first, replaces='It attributes the change to timing.'),
             dict(page=234, sentence=second)]
    context['selection_record'] = dict(review_source_notes={decision.insight_id: notes})
    original = deepcopy(selection)
    citation, = planned_source_citations(selection, context, result)
    assert citation['reviewed_source_notes'] == [f'The source states, “{s}”' for s in (first,second)]
    assert citation['source_pages'] == [234] and selection == original
    notes[0]['replaces'] = 'It attributes the change to volume.'
    with pytest.raises(ValueError, match='complete displayed sentence'):
        planned_source_citations(selection, context, result)


def test_rewritten_paragraph_keeps_previously_verified_disclosure_and_source_cells():
    from adaptive_document_agent.agent.review_source_notes import revised_source_notes
    result, note = note_data()
    target = 'The filing reported a decline.'
    note.replaces = target
    original = [note.model_dump()]
    assert revised_source_notes(original, [target]) == original
    new = ['The filing describes a change in payment terms.']
    revised = revised_source_notes(original, new)
    assert 'replaces' not in revised[0] and original[0]['replaces'] == target
    rows = []
    parts, ids = with_source_notes(new, set(), revised, result, [], result.observations, bullet_rows=rows)
    assert parts[0] == new[0] and note.sentence in parts[1] and ids == {'a'} and rows == [[], ['a']]
    with pytest.raises(ValueError, match='outside this finding'):
        with_source_notes(new, set(), revised, result, [], [])
    for ambiguous in ([target, target], ['They wrote '+target], [target.lower()], [target[:-1]+'!']):
        with pytest.raises(ValueError, match='complete displayed sentence'):
            with_source_notes(ambiguous, set(), revised_source_notes(original, ambiguous),
                              result, [], result.observations)


def test_nested_publisher_attribution_preserves_the_authored_subject():
    driver=NS(description='The filing characterizes equipment as relatively stable.',scope='June 30, 2024')
    text='For 2024-06-30, the source reports that the filing characterizes equipment as relatively stable.'
    assert source_owned_chart_sentences([text],[driver])==[text.replace('the source reports that ','')]
