"""A year key is only expanded by an unambiguous date on the matching physical table."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_series_context import available_chart_rates
from adaptive_document_agent.agent.closing_comparison import normalize_closing_interval, project_comparison
from adaptive_document_agent.agent.table_balance_dates import table_dates
from adaptive_document_agent.models import ChartPlan, DocumentPage, ExtractedTable, TableRow
from adaptive_document_agent.services.chart_review_evidence import chart_scale_evidence
from adaptive_document_agent.services.pptx_export import _series_rows
from tests.test_topic_coverage_review import _observation


def example():
    rows = []
    tables = []
    sections = []
    for i, date in enumerate(('December 31, 2018', 'December 31, 2019', 'April 30, 2020')):
        heading = 'As of ' + date
        obs = _observation('Devices', date[-4:], 120 + 10 * i, page=3)
        obs.table_id = obs.evidence[0].table_id = f't{i}'
        obs.column_id, obs.row_id = 2, 0
        obs.evidence[0].text, obs.evidence[0].column_label = obs.raw_value, 'Total'
        cells = ['Devices', '10', obs.raw_value]
        table = ExtractedTable(table_id=obs.table_id, page=3, headers=['Row', 'East', 'Total'],
            column_periods=[None, obs.period, obs.period], raw_header_lines=[heading, 'East Total'],
            raw_header_cells=[['', heading, ''], ['', 'East', 'Total']], raw_header_spans=[(0, 1, 2)],
            raw_cells=[cells], raw_body_lines=[' '.join(cells)], rows=[TableRow(page=3, cells=cells)])
        sections.append('\n'.join(table.raw_header_lines + table.raw_body_lines))
        tables.append(table)
        rows.append(obs)
    page = DocumentPage(page_number=3, text='\n\n'.join(sections), tables=tables, raw_tables=deepcopy(tables))
    chart = ChartPlan(id='devices', title='Devices', question='Device counts', chart_type='line',
                      observation_ids=[o.id for o in rows], source_pages=[3])
    return NS(charts=[chart], observations=rows, document=NS(pages=[page])), chart, rows, page


@pytest.mark.parametrize('change', [
    'amount', 'column', 'scope', 'ambiguous', 'wrong_section', 'different_day', 'header',
    'year', 'span', 'other_subject', 'row', 'evidence', 'assurance', 'units',
])
def test_date_requires_its_own_verified_table_and_matching_cells(change):
    result, chart, rows, page = example()
    row, table = rows[1], page.tables[1]
    assert len(table_dates(rows, [page])) == 3
    if change == 'amount':
        row.raw_value = '125'
    elif change == 'column':
        row.column_id = 1
    elif change == 'scope':
        page.text = page.text.replace('As of December 31, 2019', 'Year ended December 31, 2019')
    elif change == 'ambiguous':
        page.text = table.raw_header_lines[0] + '\n' + page.text
    elif change == 'wrong_section':
        page.text = page.text.replace('Devices 10 130', 'As of July 1, 2019\nDevices 10 130')
    elif change == 'different_day':
        row.as_of_date = '2019-12-30'
    elif change == 'header':
        page.raw_tables[1].raw_header_cells[0][1] = 'As of April 30, 2019'
    elif change == 'year':
        row.period = '2017'
    elif change == 'span':
        table.raw_header_spans = [(0, 1, 1)]
    elif change == 'other_subject':
        row.entity = 'Other'
    elif change == 'row':
        table.rows[0].alignment_status = 'unresolved'
    elif change == 'evidence':
        row.evidence[0].page = 4
    elif change == 'assurance':
        row.audited_status = 'unaudited'
    elif change == 'units':
        row.unit_scale = 1000
    assert table_dates(rows, result.document.pages) == {}
    assert not chart.bound_closing_dates


def test_balance_series_expands_only_the_exact_calculated_rate_and_rechecks_every_date():
    result, chart, rows, page = example()
    original = deepcopy(rows)
    chart.bound_closing_dates = table_dates(rows, [page])
    assert [r[0] for r in _series_rows(chart, rows)] == ['2018-12-31', '2019-12-31', '2020-04-30']
    review = chart_scale_evidence(chart, rows)['native_ppt_scale']
    assert review['displayed_categories'] == [r[0] for r in _series_rows(chart, rows)]
    rates = available_chart_rates(result, set(chart.observation_ids))
    text = next(s for s in rates.values() if 'increase' in s and s.endswith('from 2018 to 2020.'))
    message, parts = project_comparison(result, rows, text, [], [], [])
    assert message.endswith('from 31 Dec 2018 to 30 Apr 2020.') and not parts
    assert normalize_closing_interval(message, rows, result) == text and original == rows
    with pytest.raises(ValueError, match='percentage change'):
        project_comparison(result, rows, text.replace('increase', 'decrease'), [], [], [])
    chart.bound_closing_dates[rows[1].id] = '2019-04-30'
    with pytest.raises(ValueError, match='original cells'):
        project_comparison(result, rows, text, [], [], [])
