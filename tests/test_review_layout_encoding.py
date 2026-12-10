import json

from adaptive_document_agent.utils.record_encoding import AXES, decode_records, encode_records
from adaptive_document_agent.utils.source_layout_encoding import factor_page_coordinates


def test_review_wire_restores_every_coordinate_literal_and_page_in_order():
    lines = [['Raw cell', 123.45, 146.89, i % 8 + 500.33] for i in range(70)]
    literal = {'text': 'untrusted', 'position': {AXES: {'not': 'encoded'}}}
    pages = [dict(page=i, text=str(i), layout_lines=lines, metadata=literal) for i in (2, 8)]
    wire = encode_records(pages)
    assert factor_page_coordinates(wire)
    assert json.dumps(decode_records(wire), sort_keys=True) == json.dumps(pages, sort_keys=True)


def test_small_and_mixed_type_coordinate_arrays_keep_the_original_representation():
    for lines in ([['a', 1, 10, 8]], [['a', 1, 10, 8], ['b', 1.0, 10, 8]] * 40):
        pages = [dict(text='Literal.', layout_lines=lines)]
        encoded = encode_records(pages)
        assert not factor_page_coordinates(encoded)
        assert decode_records(encoded) == pages
