"""A disagreement is publishable as a disclosure, never as a guessed reconciliation."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.closing_comparison import (
    bind_comparison, closing_dates, normalize_closing_interval, project_comparison,
    same_chart_inputs,
)
from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote
from adaptive_document_agent.document_model import DocumentIndex
from adaptive_document_agent.models import ChartPlan, DocumentPage
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from adaptive_document_agent.services.chart_review_evidence import chart_scale_evidence
from adaptive_document_agent.services.pptx_export import _series_rows
from adaptive_document_agent.ui.charts import chart_rows
from tests.test_p0_composition import observation


def example():
    values = [12000, 22000, 54321]
    rows = [observation(f'o{i}', 'Deposits', value, f'FY{2020+i}') for i, value in enumerate(values)]
    for i, o in enumerate(rows, 1):
        o.period_basis = 'FY'
        o.period_type = 'fiscal_year'
        o.row_id, o.column_id = 1, i
        o.table_id = o.evidence[0].table_id = 't'
        o.evidence[0].column_label = o.period
    header = ['Year ended 30 June', '2020 2021 2022']
    table = ExtractedTable(table_id='t', page=2, headers=['Row', *[o.period for o in rows]],
        column_periods=[None, *[o.period for o in rows]], raw_header_lines=header,
        rows=[TableRow(page=3, cells=[label, *map(str, values)]) for label in
              ['Deposits at the end of the year', 'Deposits']])
    pages = [DocumentPage(page_number=2, text='First page', tables=[table]),
             DocumentPage(page_number=3, text='\n'.join(header))]
    chart = ChartPlan(id='chart', title='Deposits', question='Closing amounts', chart_type='bar',
                      observation_ids=[o.id for o in rows], source_pages=[3])
    note = ReviewSourceNote(page=4, sentence='From June 30, 2021 to June 30, 2022, the company '
        'reported an increase of USD 45 thousand in deposits.', replaces='The original explanation.')
    verdict = NS(accepted=False, source_note=note,
        reason='Point-in-time balances do not reconcile with the USD 45 thousand increase.')
    slide = NS(chart_ids=['chart'], calculation_ids=[], bullets=[note.replaces])
    return NS(charts=[chart], document=NS(pages=pages)), slide, rows, verdict


@pytest.mark.parametrize('fault', ['header', 'page', 'order', 'closing', 'table', 'amount', 'evidence',
                                   'ambiguity', 'basis', 'different_day'])
def test_year_key_alone_never_supplies_a_closing(fault):
    result, _, rows, _ = example()
    pages = result.document.pages
    table = pages[0].tables[0]
    if fault == 'header':
        table.raw_header_lines[0] = 'Year ended 31 December'
    if fault == 'page':
        pages[1].text = '2020 2021 2022'
    if fault == 'order':
        table.column_periods[1:] = reversed(table.column_periods[1:])
    if fault == 'closing':
        table.rows[0].cells[0] = 'Opening balance'
    if fault == 'table':
        table.rows[0].page = 2
    if fault == 'amount':
        table.rows[0].cells[-1] = '54322'
    if fault == 'evidence':
        rows[0].evidence[0].column_label = 'FY2001'
    if fault == 'ambiguity':
        pages[1].text += '\n' + pages[1].text
    if fault == 'basis':
        rows[1].unit_scale = 100
    if fault == 'different_day':
        rows[1].period_end = '2021-06-29'
    assert closing_dates(rows, pages) == {}


@pytest.mark.parametrize('fault', ['rounded', 'currency', 'endpoint', 'unreviewed', 'missing', 'other_row'])
def test_no_change_projection_on_unmatched_or_rounded_comparisons(fault):
    result, slide, rows, verdict = example()
    note = verdict.source_note
    if fault == 'rounded':
        note.sentence = note.sentence.replace('45 thousand', '32 thousand')
        verdict.reason = verdict.reason.replace('45 thousand', '32 thousand')
    if fault == 'currency':
        note.sentence = note.sentence.replace('USD', 'EUR')
        verdict.reason = verdict.reason.replace('USD', 'EUR')
    if fault == 'endpoint':
        note.sentence = note.sentence.replace('June 30, 2021', 'July 1, 2021')
    if fault == 'unreviewed':
        verdict.accepted = True
    if fault == 'missing':
        note.replaces = None
    if fault == 'other_row':
        rows[1].row_id = 0
    assert not bind_comparison(result, slide, rows, verdict)
    assert not slide.calculation_ids and 'bound_closing_dates' not in result.charts[0].model_dump()


def test_rechecked_chart_and_prose_project_same_dates_and_calculated_amount():
    result, slide, rows, verdict = example()
    raw = deepcopy(rows)
    assert bind_comparison(result, slide, rows, verdict)
    chart, = result.charts
    dates = ['2020-06-30', '2021-06-30', '2022-06-30']
    assert [v[0] for v in _series_rows(chart, rows)] == dates
    assert [v['Label'] for v in chart_rows(chart, DocumentIndex(rows))] == dates
    assert chart_scale_evidence(chart, rows)['native_ppt_scale']['displayed_categories'] == dates
    note = verdict.source_note
    original = 'Change from FY2020 to FY2022.'
    quote = f'The source states, “{note.sentence}”'
    message, parts = project_comparison(result, rows, original, [quote], [], [note])
    assert 'from 30 Jun 2020 to 30 Jun 2022' in message
    assert 'USD 32.321 thousand' in parts[0] and parts[0].endswith(quote)
    assert 'does not reconcile' in parts[0] and 'USD 45 thousand' in parts[0]
    assert rows == raw and chart.closing_change_id in slide.calculation_ids
    assert normalize_closing_interval(message, rows, result) == original
    altered = message.replace('30 Jun 2020', '29 Jun 2020')
    assert normalize_closing_interval(altered, rows, result) == altered
    chart.bound_closing_dates[rows[0].id] = '2020-06-29'
    with pytest.raises(ValueError, match='header or cells'):
        project_comparison(result, rows, original, [quote], [], [note])


@pytest.mark.parametrize('fault', [None, 'title', 'order', 'date', 'calculation', 'copy', 'owner'])
def test_reusing_brief_requires_unchanged_chart_inputs_and_a_rebound_display(monkeypatch, fault):
    from adaptive_document_agent.agent import retained_page_sources
    result, slide, rows, verdict = example()
    previous = deepcopy(result)
    result.observations = rows
    slide.id = 's'
    result.presentation_plan = NS(slides=[slide])
    assert bind_comparison(result, slide, rows, verdict)
    chart, = result.charts
    if fault == 'title':
        chart.title = 'Another measure'
    if fault == 'order':
        chart.observation_ids.reverse()
    if fault == 'date':
        chart.bound_closing_dates[rows[1].id] = '2021-12-31'
    if fault == 'calculation':
        slide.calculation_ids = []
    if fault == 'owner':
        slide.chart_ids = []
    monkeypatch.setattr(retained_page_sources, 'bound_authored_context',
                        lambda *_: {} if fault == 'copy' else {'s': True})
    assert same_chart_inputs(previous, result) == (fault is None)
