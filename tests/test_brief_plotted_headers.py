"""A separate comparison needs its own physical period evidence, even under an annual plot."""
from copy import deepcopy
from types import SimpleNamespace as Obj

import pytest

from adaptive_document_agent.agent.brief_evidence_blocks import evidence_blocks
from adaptive_document_agent.agent.brief_period_links import with_plotted_period_headers
from adaptive_document_agent.agent.brief_plotted_headers import supply_plotted_headers
from adaptive_document_agent.agent.linked_decision_brief import ProposedPoint


HEADER = ('Production volumes\nYears ended 31 March     Six months ended 30 September\n'
          '            2022  2023        2023        2024\n'
          '           units units       units       units\n                            (Preliminary)')
ROW = 'Parts\n   ordered   568    410         317         225'


def case():
    cells = ['Parts ordered', '568', '410', '317', '225']
    periods = [None, 'FY2022', 'FY2023', '6M2023', '6M2024']
    row = Obj(cells=cells, page=7, column_periods=[], alignment_status='resolved')
    table = Obj(table_id='t', raw_header_lines=[' '.join(s.split()) for s in HEADER.splitlines()],
                raw_cells=[cells.copy()], raw_cells_include_headers=False, column_periods=periods,
                source_layout_status='checked', rows=[row], page=7)
    page = Obj(page_number=7, text=HEADER + '\nSubassemblies\n' + ROW, tables=[table])
    readings = [Obj(id=i, row_id=0, column_id=i, metric_original=cells[0], raw_value=cells[i],
                    period=periods[i], table_id='t', validation_status='valid',
                    evidence=[Obj(page=7, text=cells[i], table_id='t')]) for i in range(1,5)]
    plan = Obj(slides=[Obj(id='plot', slide_type='analysis', chart_ids=['bars'])])
    result = Obj(document=Obj(pages=[page]), observations=readings, presentation_plan=plan,
                 charts=[Obj(id='bars', observation_ids=[1,2])])
    point = ProposedPoint(heading='Orders fell',
        judgment='Orders fell from FY2022 to FY2023 and separately from preliminary 6M2023 to 6M2024.',
        source_block_ids=['p7_b1'], exhibit_ids=['plot'])
    return result, point, {7:ROW, 9:'Explanations from a different page.'}


def test_restore_literal_whitespace_and_assurance_without_expanding_chart_or_rewriting_claim():
    result, point, excerpts = case()
    original = deepcopy(result)
    blocks = evidence_blocks(excerpts)
    old = deepcopy(blocks)
    supply_plotted_headers(excerpts, blocks, result)
    supply_plotted_headers(excerpts, blocks, result)
    assert blocks == {**old, 'p7_b3': dict(page=7, text=HEADER)}
    assert excerpts[7] == ROW + '\n[SEPARATE SOURCE PASSAGE]\n' + HEADER
    fixed = with_plotted_period_headers(point, blocks, result)
    assert fixed.source_block_ids == ['p7_b1', 'p7_b3']
    assert fixed.model_copy(update={'source_block_ids': ['p7_b1']}) == point
    assert with_plotted_period_headers(fixed, blocks, result) is fixed
    assert original == result


@pytest.mark.parametrize('bad', ['ambiguous_header', 'ambiguous_row', 'wrong_grid', 'unchecked', 'partial',
                                 'misaligned', 'row_page', 'table_page', 'unplotted', 'other_table',
                                 'wrong_order', 'grid_with_header', 'conflicting_periods', 'gapped_header',
                                 'unknown_layout', 'duplicate_table', 'excess_size', 'unretained'])
def test_do_not_inject_unproven_table_context(bad):
    result, _, excerpts = case()
    page = result.document.pages[0]
    table = page.tables[0]
    if bad == 'ambiguous_header':
        page.text += '\n' + HEADER
    if bad == 'ambiguous_row':
        page.text += '\n' + ROW
    if bad == 'wrong_grid':
        table.raw_cells[0][2] = '411'
    if bad == 'unchecked':
        table.source_layout_status = 'unchecked'
    if bad == 'partial':
        excerpts[7] = ROW[:-4]
    if bad == 'misaligned':
        table.rows[0].alignment_status = 'ambiguous'
    if bad == 'row_page':
        table.rows[0].page += 1
    if bad == 'table_page':
        table.page += 1
    if bad == 'unplotted':
        result.charts[0].observation_ids = [5]
    if bad == 'other_table':
        for obs in result.observations:
            obs.evidence[0].table_id = 'other'
    if bad == 'wrong_order':
        page.text = ROW + '\n' + HEADER
    if bad == 'grid_with_header':
        table.raw_cells_include_headers = True
    if bad == 'conflicting_periods':
        table.rows[0].column_periods = list(reversed(table.column_periods))
    if bad == 'gapped_header':
        page.text = page.text.replace('Six months', 'Two other words Six months')
    if bad == 'unknown_layout':
        table.raw_cells_include_headers = None
    if bad == 'duplicate_table':
        page.tables.append(deepcopy(table))
    if bad == 'excess_size':
        page.text = page.text.replace('31 March', '31' + ' '*1800 + 'March')
    if bad == 'unretained':
        result.presentation_plan.slides[0].chart_ids = []
    before = excerpts.copy()
    blocks = evidence_blocks(excerpts)
    supply_plotted_headers(excerpts, blocks, result)
    assert blocks == evidence_blocks(before) and excerpts == before


@pytest.mark.parametrize('bad', ['different_row', 'other_page', 'other_table', 'wrong_cell', 'missing',
                                 'invalid', 'bad_quote', 'ambiguous_period', 'no_plotted_interval',
                                 'missing_interim', 'altered', 'overflow', 'other_horizon'])
def test_shared_year_cannot_authorize_a_separate_comparison(bad):
    result, point, excerpts = case()
    excerpts[7] += '\n[SEPARATE SOURCE PASSAGE]\n' + HEADER
    blocks = evidence_blocks(excerpts)
    supply_plotted_headers(excerpts, blocks, result)
    assert len(blocks) == 3
    obs = result.observations[2]
    if bad == 'different_row':
        obs.row_id = 1
    if bad == 'other_page':
        obs.evidence[0].page = 2
    if bad == 'other_table':
        obs.table_id = 'another'
    if bad == 'wrong_cell':
        obs.column_id = 2
    if bad == 'missing':
        result.observations.remove(obs)
    if bad == 'invalid':
        obs.validation_status = 'invalid'
    if bad == 'bad_quote':
        obs.evidence[0].text = '000'
    if bad == 'ambiguous_period':
        result.observations.append(deepcopy(obs))
    if bad == 'no_plotted_interval':
        point.judgment = 'Orders fell from 6M2023 to 6M2024.'
    if bad == 'missing_interim':
        point.judgment += ' Revisit in 6M2025.'
    if bad == 'altered':
        blocks['p7_b2']['text'] += ' invented'
    if bad == 'overflow':
        for i in range(7):
            blocks[str(i)] = dict(page=9,text='Explanations from a different page.')
            point.source_block_ids.append(str(i))
    if bad == 'other_horizon':
        point.judgment = point.judgment.replace('6M2023','3M2023')
    assert with_plotted_period_headers(point, blocks, result) is point
