import pytest
from pptx.enum.chart import XL_MARKER_STYLE

from adaptive_document_agent.models import ChartPlan
from adaptive_document_agent.services.chart_comparison_layout import align_comparison_axes, split_change_caption
from adaptive_document_agent.services.pptx_export import _add_native_chart, _unit_label
from tests.test_p0_composition import observation
from tests.test_presentation_brief import blank_deck


def panel(slide, name, amounts, unit='days', periods=('FY2023', 'FY2024')):
    points = [observation(f'{name}-{p}', name, v, p, unit=unit) for p, v in zip(periods, amounts)]
    plan = ChartPlan(id=name, title=name, question='Which periods changed?', chart_type='line',
                     observation_ids=[o.id for o in points], source_pages=[3])
    bounds = (0.5, 2, 4.0, 3.0)
    scale, label = _add_native_chart(slide, plan, points, bounds)
    return slide.shapes[-1].chart, points, scale, _unit_label(points, label), bounds


@pytest.mark.parametrize('other,unit,periods,shared', [
    ((65, 136), 'days', ('FY2023', 'FY2024'), True),
    ((3, 4), 'days', ('FY2023', 'FY2024'), False),
    ((65, 136), 'currency', ('FY2023', 'FY2024'), False),
    ((65, 136), 'days', ('FY2022', 'FY2023'), False),
    ((-65, -136), 'days', ('FY2023', 'FY2024'), False),
])
def test_neighboring_axes_only_share_a_comparable_scale(other, unit, periods, shared):
    deck = blank_deck()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    panels = [panel(slide, 'Inventory', (297, 241)), panel(slide, 'Receivables', other, unit, periods)]
    axes = [p[0].value_axis for p in panels]
    original = [(axis.minimum_scale, axis.maximum_scale, axis.major_unit) for axis in axes]
    align_comparison_axes(panels)
    actual = [(axis.minimum_scale, axis.maximum_scale, axis.major_unit) for axis in axes]
    if shared:
        assert actual[0] == actual[1]
    else:
        assert actual == original
    assert panels[1][0].series[0].values == other


def test_rate_labels_keep_workbook_points_and_show_a_literal_percent():
    deck = blank_deck()
    chart, *_ = panel(deck.slides.add_slide(deck.slide_layouts[6]), 'Margin', (18.3, 26.5), 'percent')
    assert chart.series[0].values == (18.3, 26.5)
    assert chart.plots[0].data_labels.number_format.startswith('0.0"%"')
    assert chart.value_axis.tick_labels.number_format.startswith('#,##0"%"')
    assert chart.series[0].marker.style == XL_MARKER_STYLE.CIRCLE


def test_change_retains_its_basis_and_only_removes_the_exact_displayed_unit():
    assert split_change_caption('FY2023 to FY2025: +71.0 days', 'days') == ('FY2023 to FY2025', '+71')
    assert split_change_caption('FY2023 to FY2025: +6.5 pp', '%') == ('FY2023 to FY2025', '+6.5 pp')
    assert split_change_caption('FY2025: Hardware has the largest share (55.0%)', 'Share (%)') is None
