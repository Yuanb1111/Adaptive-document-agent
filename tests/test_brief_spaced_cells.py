from types import SimpleNamespace

import pytest

from adaptive_document_agent.services.brief_spaced_cells import separated_cells
from adaptive_document_agent.services.quantity_notation import literal_quantity_numbers


@pytest.mark.parametrize('boxes,expected', [
    ([('33',10,16,20),('604',32,41,20),('640',58,67,20)], {'33','604','640'}),
    ([('33',10,16,20),('604',18,27,20),('640',30,39,20)], {'33604640'}),
    ([('33',10,16,20),('604',32,41,21),('640',58,67,20)], {'33604640'}),
    ([('33 604 640',10,43,20)], {'33604640'}),
])
def test_spaced_integers_follow_original_pdf_column_positions(boxes,expected):
    original='Counts 33 604 640 units'
    page=SimpleNamespace(page_number=2,reading_rotation=0,text=original,text_blocks=[dict(lines=[
        dict(text=label,bbox=(left,y,right,y+5)) for label,left,right,y in boxes])])
    assert literal_quantity_numbers(separated_cells(original,page,{}),source=True)==expected
    assert page.text==original
    page.text=original+'\n'+original
    assert separated_cells(original,page,{})==original


def test_grouped_amounts_require_the_checked_line_and_its_own_resolved_row():
    line = "sales 246,728 763,824 102,456"
    row = SimpleNamespace(alignment_status="resolved", cells=["Total sales", "246,728", "", "763,824", "102,456"])
    table = SimpleNamespace(source_layout_status="checked", rows=[row], raw_body_lines=["Total", line])
    page = SimpleNamespace(text="Total\n" + line, text_blocks=[], tables=[table])
    separated = separated_cells(page.text, page, {})
    assert separated == "Total\nsales 246,728 | 763,824 | 102,456"
    assert literal_quantity_numbers(separated, source=True) == {"246728", "763824", "102456"}
    assert page.text == "Total\n" + line
    partial = "246,728 763,824"
    assert separated_cells(partial, page, {}) == partial
    table.source_layout_status = "unchecked"
    assert separated_cells(line, page, {}) == line
    table.source_layout_status = "checked"
    row.alignment_status = "unresolved"
    assert separated_cells(line, page, {}) == line
    row.alignment_status = "resolved"
    row.cells[0] = "Costs"
    assert separated_cells(line, page, {}) == line
