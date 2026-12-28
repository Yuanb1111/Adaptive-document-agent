from types import SimpleNamespace as Obj

import pytest

from adaptive_document_agent.agent.brief_numeric_revision import heading_lacks_year
from adaptive_document_agent.agent.brief_period_links import with_plotted_period_headers
from adaptive_document_agent.agent.linked_decision_brief import ProposedPoint


def _case():
    header = 'Years ended 31 March   Six months ended 30 September\n2022 2023 2023 2024'
    row = 'Orders received   568 410 317 225'
    blocks = {'h': dict(page=2, text=header), 'r': dict(page=2, text=row)}
    periods = [None, 'FY2022', 'FY2023', '6M2023', '6M2024']
    cells = ['Orders received', '568', '410', '317', '225']
    table = Obj(table_id='tab', raw_header_lines=header.splitlines(), column_periods=periods,
                rows=[Obj(cells=cells)])
    page = Obj(page_number=2, text=header + '\n' + row, tables=[table])
    obs = [Obj(id=i, period=periods[i], metric_original=cells[0], raw_value=cells[i], table_id='tab',
               evidence=[Obj(page=2, text=cells[i], table_id='tab')]) for i in range(1, 5)]
    result = Obj(document=Obj(pages=[page]), observations=obs, charts=[Obj(id='bars', observation_ids=[1, 2])],
                 presentation_plan=Obj(slides=[Obj(id='plot', chart_ids=['bars'])]))
    point = ProposedPoint(heading='Orders fell in FY2023', judgment='Orders were lower than in FY2022.',
                          source_block_ids=['r'], exhibit_ids=['plot'])
    return result, point, blocks


def test_link_printed_header_to_exact_row_without_replacing_the_authored_evidence():
    result, point, blocks = _case()
    assert heading_lacks_year(point, blocks)
    linked = with_plotted_period_headers(point, blocks, result)
    assert point.source_block_ids == ['r']
    assert linked.source_block_ids == ['r', 'h'] and linked.heading == point.heading
    assert not heading_lacks_year(linked, blocks)
    assert with_plotted_period_headers(linked, blocks, result) == linked


def test_period_link_keeps_a_blank_cell_blank_and_checks_the_other_cells():
    result, point, blocks = _case()
    result.document.pages[0].tables[0].rows[0].cells[3] = None
    assert with_plotted_period_headers(point, blocks, result) is point
    blocks['r']['text'] = blocks['r']['text'].replace('317', '')
    page = result.document.pages[0]
    page.text = page.text.replace('317', '')
    assert with_plotted_period_headers(point, blocks, result).source_block_ids == ['r','h']


@pytest.mark.parametrize('bad', ['partial', 'another_table', 'other_page', 'ambiguous', 'wrong_horizon',
                                 'unplotted', 'missing', 'capacity', 'unrelated', 'altered'])
def test_period_link_requires_its_own_unambiguous_printed_row_header_and_plot(bad):
    result, point, blocks = _case()
    if bad == 'partial':
        blocks['r']['text'] = 'Orders received   568'
    if bad == 'another_table':
        result.observations[0].evidence[0].table_id = 'other'
    if bad == 'other_page':
        blocks['h']['page'] = 3
    if bad == 'ambiguous':
        result.document.pages[0].text += '\n' + blocks['h']['text']
    if bad == 'wrong_horizon':
        point.heading = 'Orders fell in 6M2023'
    if bad == 'unplotted':
        result.charts[0].observation_ids = [1, 3, 4]
    if bad == 'missing':
        point.source_block_ids.append('unknown')
    if bad == 'capacity':
        for i in range(7):
            blocks[str(i)] = dict(page=3, text='Additional passage.')
            point.source_block_ids.append(str(i))
    if bad == 'unrelated':
        point.exhibit_ids = ['different']
    if bad == 'altered':
        blocks['h']['text'] += ' invented'
    assert with_plotted_period_headers(point, blocks, result) is point


def test_editor_can_repair_unbound_year_in_heading_before_shortening_a_long_body():
    from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft, _revise
    from tests.test_compact_summary_v111 import fixture
    result, _, _ = fixture(2)
    page = result.document.pages[0]
    page.text = 'Service expansion is planned. The timing is uncertain.'
    blocks = {'r':dict(page=page.page_number, text=page.text)}
    point = dict(heading='Timing', judgment='Service expansion remains uncertain.',
                 source_block_ids=['r'], exhibit_ids=['plot'])
    draft = DecisionDraft(title='Outlook', points=[point, dict(point, heading='Expansion')])
    packet = dict(reader_request='Explain timing.', maximum_points=3, original_blocks=blocks,
                  exhibits={'plot':dict(title='Planned service', pdf_pages=[page.page_number], rows=[])})
    calls = []

    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            calls.append(schema.__name__)
            if schema.__name__ == 'DecisionRevisions':
                return schema(point_0={**point, 'heading':'Expansion in FY2025', 'judgment':page.text * 10})
            if schema.__name__ == 'CondensedDecisionHeading':
                return schema(headings=['Plans in FY2025', 'Uncertain timing'])
            return schema(point_0=[page.text])

    fixed = _revise(Client(), result, draft, {0:['Timing: unsupported numeric claims.']}, packet, None)
    assert calls == ['DecisionRevisions', 'CondensedDecisionHeading', 'CondensedDecisionFinding']
    assert fixed.points[0].heading == 'Uncertain timing'
    assert fixed.points[0].source_block_ids == ['r']
    assert fixed.points[1] == draft.points[1]
