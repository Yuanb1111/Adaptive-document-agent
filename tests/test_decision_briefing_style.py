"""The briefing design must not rewrite approved copy or native evidence."""
import json

from pptx.oxml.ns import qn
from pptx.util import Inches
import pytest

from adaptive_document_agent.services.decision_evidence import catalogue
from adaptive_document_agent.services.decision_render import (
    _base, _charts, _table, verified_charts, verified_table,
)
from adaptive_document_agent.services.decision_style import row_separator
from adaptive_document_agent.services.fourier_brand import BORDER, DEEP_PURPLE, PRIMARY, SURFACE, WHITE
from adaptive_document_agent.services.pptx_export import _add_cover
from tests.test_body_data_index_v134 import roundtrip
from tests.test_decision_edition import evidence, proposal
from tests.test_presentation_brief import blank_deck
from tests.test_presentation_identity_contents import _resolved_result


def briefing(layout):
    deck = blank_deck()
    deck._ada_consulting = True
    panel = proposal().exhibits[0]
    panel.layout = layout
    rows = catalogue(evidence())
    slide, _, _ = _base(deck, '1', panel)
    if layout != 'table':
        _charts(slide, panel, rows, 1.55, 5.30)
    if layout != 'charts':
        _table(slide, panel, rows, 1.55, 5.30, False)
    return roundtrip(deck).slides[-1], panel, rows


def test_native_chart_marks_only_the_closing_period_and_retains_signs_and_captions():
    slide, panel, rows = briefing('charts')
    assert len(verified_charts(slide, panel, rows)) == 2
    for shape in slide.shapes:
        if not shape.has_chart:
            continue
        series, = shape.chart.series
        assert tuple(series.values) == (-110, 120)
        assert [str(p.format.fill.fore_color.rgb) for p in series.points] == [BORDER, PRIMARY]
    for ph in slide.placeholders:
        if ph.placeholder_format.idx in (14, 15, 16):
            assert ph.left == Inches(.47)
    assert str(slide.background.fill.fore_color.rgb) == WHITE


@pytest.mark.parametrize('layout', ['table', 'chart_table'])
def test_table_orientation_controls_emphasis_without_changing_any_cell(layout):
    slide, panel, rows = briefing(layout)
    table, = [s.table for s in slide.shapes if s.has_table]
    assert verified_table(table, panel, rows, False)
    assert str(table.cell(0, 0).fill.fore_color.rgb) == DEEP_PURPLE
    for i, row in enumerate(table.rows):
        if not i:
            continue
        for j, cell in enumerate(row.cells):
            focus = i == len(table.rows)-1 if layout == 'chart_table' else j == len(table.columns)-1
            assert str(cell.fill.fore_color.rgb) == (SURFACE if focus else WHITE)
            props = cell._tc.tcPr
            for edge in ('lnL', 'lnR'):
                assert props.find(qn('a:' + edge)).find(qn('a:noFill')) is not None
            if i < len(table.rows)-1:
                assert props.find(qn('a:lnB')).find(qn('a:solidFill')) is not None


def test_rules_only_in_unoccupied_space():
    slide, _, _ = briefing('charts')
    count = len(slide.shapes)
    row_separator(slide, 5.30, 5.33)
    assert len(slide.shapes) == count
    row_separator(slide, 5.30, 5.46)
    separator = slide.shapes[-1]
    assert separator.name == 'briefing:separator'
    assert separator.top > Inches(5.30) and separator.top + separator.height < Inches(5.46)


@pytest.mark.parametrize('distinct', [False, True])
def test_cover_displays_each_approved_line_once_without_inventing_a_subtitle(distinct):
    result = _resolved_result()
    title = result.presentation_plan.company.name
    purpose = 'Which service needs additional capacity?' if distinct else title
    deck = blank_deck()
    _add_cover(deck, result, title=title, purpose=purpose)
    slide = roundtrip(deck).slides[-1]
    visible = [' '.join(s.text.split()) for s in slide.shapes if s.has_text_frame]
    assert visible.count(title) == 1
    assert visible.count(purpose) == 1
    assert bool([ph for ph in slide.placeholders if ph.placeholder_format.idx == 15]) == distinct
    notes = json.loads(slide.notes_slide.notes_text_frame.text)
    assert notes['document_purpose'] == purpose
