"""A separated column total can close a block, while dates in a stub keep their owner."""
import pytest

from adaptive_document_agent.extraction.comparison_context import section_boundaries
from adaptive_document_agent.extraction.ruled_source_tables import _grid, _ruled_boundaries
from tests.test_printed_reporting_periods import _line
from tests.test_source_header_scope_v141 import analytical, literal


def _sample():
    lines = [_line(0, [(108, '2021'), (188, '2022')]),
             _line(10, [(10, 'Receipts'), (117, '5'), (197, '7')]),
             _line(24, [(10, 'All transfers'), (111, '(6)'), (191, '(9)')]),
             _line(38, [(10, 'Other items')]),
             _line(48, [(10, 'Supplies delivered in')]),
             _line(58, [(19, 'winter'), (117, '3'), (197, '5')]),
             _line(68, [(10, 'Spare parts'), (117, '1'), (197, '2')])]
    guides = [(a,y,a+21) for y in (20,34) for a in (97,177)]
    return lines, guides


def test_separate_column_rules_keep_a_new_heading_separate_from_wrapped_label():
    lines, guides = _sample()
    _, body, _ = _grid(lines, 10, 205, guides)
    assert ['Other items', '', ''] in body
    assert ['Supplies delivered in winter', '3', '5'] in body
    assert _ruled_boundaries(body, lines, guides, 10) == [body.index(['All transfers','(6)','(9)'])]


@pytest.mark.parametrize('change', ['one', 'full', 'split', 'different', 'indented', 'ambiguous'])
def test_require_both_rules_over_every_value_column_and_the_complete_label(change):
    lines, guides = _sample()
    row = ['All transfers', '(6)', '(9)']
    if change == 'one':
        guides.pop()
    if change == 'full':
        guides = [(10,20,205),(10,34,205)]
    if change == 'split':
        guides[-1] = (177,37,198)
    if change == 'different':
        row[0] = 'All deliveries'
    if change == 'indented':
        lines[2] = _line(24, [(25, row[0]), (111, '(6)'), (191, '(9)')])
    if change == 'ambiguous':
        lines.append(lines[2])
    assert not _ruled_boundaries([row], lines, guides, 10)


def test_two_identical_snapshot_stubs_never_lose_their_section():
    src = literal([['', 'Year ended 31 March', ''], ['', '2023', '2024'], ['', 'USD’000','USD’000']],
                  [['Receipts:', '', ''],['At 30 June 2024', '70','85'],
                   ['Payments:', '', ''],['At 30 June 2024', '41','23']], spans=[(0,1,2)])
    src.ruled_row_boundaries = [1,3]
    table = analytical(src)
    assert not section_boundaries(table)
    table.rows[1].cells[0] = table.raw_cells[1][0] = 'Net increase'
    assert section_boundaries(table) == {1,3}
    table.column_periods = [None, None, None]
    assert not section_boundaries(table)
