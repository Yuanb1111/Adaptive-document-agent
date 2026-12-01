import pytest
from io import BytesIO

from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE

from adaptive_document_agent.document_model import DocumentIndex
from adaptive_document_agent.models import ChartPlan, DocumentPage, ExtractedTable, TableRow
from adaptive_document_agent.services.composition_spotlight import draw_spotlight, select_spotlight
from test_p0_composition import observation, result_for


def reconciled_series():
    periods = ['FY2023', 'FY2024']
    amounts = {'Services': [60, 75], 'Equipment': [40, 75], 'Sales': [100, 150]}
    observations, charts, rows = [], [], []
    for name, values in amounts.items():
        total = name == 'Sales'
        metric = name if total else f'{name}: Amount'
        group = [observation(name + p, metric, value, p) for p, value in zip(periods, values)]
        for item in group:
            item.evidence[0].table_id = 'income' if total else 'breakdown'
            item.evidence[0].row_label = name
            item.evidence[0].column_label = 'Amount'
        observations.extend(group)
        charts.append(ChartPlan(id=name, title=name, question='How did sales change?', chart_type='bar',
                                observation_ids=[o.id for o in group], source_pages=[3]))
        rows.append(TableRow(cells=['Total' if total else name, *map(str, values)], page=3))
    table = ExtractedTable(table_id='breakdown', page=3, rows=rows, column_periods=[None, *periods],
                           column_types=['label', 'amount', 'amount'], column_scales=[None, 1, 1],
                           column_currencies=[None, 'USD', 'USD'])
    result = result_for(observations, charts)
    result.document.pages = [DocumentPage(page_number=3, tables=[table])]
    return charts, observations, result.document


def test_reconciled_series_identify_the_growing_share_and_preserve_source_cells():
    charts, observations, document = reconciled_series()
    before = [o.model_dump() for o in observations]
    selected = select_spotlight(list(reversed(charts)), DocumentIndex(observations), document)
    assert selected.category == 'Equipment'
    assert selected.shares == pytest.approx((.4, .5))
    assert selected.growth_contribution == pytest.approx(.7)
    assert selected.total.id == 'Sales'
    assert selected.stack.composition_table_id == 'breakdown'
    assert [o.model_dump() for o in observations] == before


@pytest.mark.parametrize('problem', ['total', 'part', 'period', 'scope', 'mixed_rows', 'scale', 'null_label'])
def test_ambiguous_composition_preserves_the_original_chart_selection(problem):
    charts, observations, document = reconciled_series()
    table = document.pages[0].tables[0]
    if problem == 'total':
        table.rows[-1].cells[-1] = '151'
    elif problem == 'part':
        table.rows[0].cells[1] = '70'
    elif problem == 'period':
        observations[-1].period_end = '2024-06-30'
    elif problem == 'scope':
        observations[-1].entity = 'Subsidiary'
    elif problem == 'mixed_rows':
        a, b = (chart.observation_ids for chart in charts[:2])
        a[0], b[0] = b[0], a[0]
    elif problem == 'scale':
        table.column_scales[-1] = None
    else:
        table.rows[-1].cells[0] = None
    assert select_spotlight(charts, DocumentIndex(observations), document) is None


def test_share_can_rise_while_total_falls():
    charts, observations, document = reconciled_series()
    table = document.pages[0].tables[0]
    for item, row, amount in zip(observations[1::2], table.rows, (35, 45, 80)):
        item.value = amount
        item.raw_value = row.cells[-1] = str(amount)
    selected = select_spotlight(charts, DocumentIndex(observations), document)
    assert selected.shares == pytest.approx((.4, 45 / 80))
    assert selected.growth_contribution is None


def test_layout_preserves_all_three_editable_series_when_saved():
    charts, observations, document = reconciled_series()
    selected = select_spotlight(charts, DocumentIndex(observations), document)
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    assert draw_spotlight(slide, selected, 1.4, 6.8, 13.33, '')
    stream = BytesIO()
    deck.save(stream)
    native = [s.chart for s in Presentation(stream).slides[0].shapes if s.has_chart]
    assert native[0].chart_type == XL_CHART_TYPE.COLUMN_STACKED
    assert {s.name: s.values for s in native[0].series} == {'Equipment': (40, 75), 'Services': (60, 75)}
    assert native[1].series[0].values == (100, 150)
    assert all(c.part.chart_workbook.xlsx_part is not None for c in native)
    assert '70.0% of total growth' in [s.text for s in slide.shapes if s.has_text_frame]
