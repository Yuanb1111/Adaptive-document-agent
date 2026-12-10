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
