"""Wire compression must retain every literal type, value and record."""
import json

import pytest

from adaptive_document_agent.utils.record_encoding import encode_records, encode_record_runs, decode_records, TABLE, RUNS


def test_repeated_metadata_is_inherited_without_dropping_blank_values_or_geometry():
    rows = [dict(raw=f'({n}.00)', unit='RMB in thousands', status='unknown', optional=None,
                 bbox=[1.125, 2.25, 3.5, 4.75]) for n in range(30)]
    wire = encode_records(rows)
    assert wire[TABLE]['constants']['optional'] is None
    assert wire[TABLE]['columns'] == ['raw']
    assert decode_records(wire) == rows
    assert len(json.dumps(wire)) < len(json.dumps(rows)) / 2


@pytest.mark.parametrize('cells', [[True, 1, 1.0], [[True], [1], [1.0]],
    [{'x': True}, {'x': 1}, {'x': 1.0}], [-0.0, 0.0, 0]])
def test_equal_python_values_do_not_erase_distinct_json_types(cells):
    rows = [dict(unit='A long shared literal unit', raw=cell) for cell in cells]
    decoded = decode_records(encode_records(rows))
    assert json.dumps(decoded) == json.dumps(rows)


def test_all_constant_rows_retain_multiplicity_and_reserved_literal_objects():
    rows = [dict(note={'$record_table': {'constants': {'raw': 'literal'}}}, empty='')] * 12
    assert decode_records(encode_records(rows)) == rows


def test_table_runs_preserve_original_order_source_ids_and_literal_objects():
    rows = []
    for table in ('first', 'second', 'first'):
        table_id = f'opaque_original_table_id_{table}'
        for n in range(12):
            rows.append(dict(table_id=table_id, id=f'original_source_{len(rows)}', raw='(24.00)',
                text=f'Literal passage from {table}, including  —  and a newline.\n',
                layout=[23.75, 18.125, -0.0], literal={RUNS: [['source data']]}, cell=n))
    grouped = encode_record_runs(rows, 'table_id')
    assert len(grouped[RUNS]) == 3
    assert len(json.dumps(grouped)) < len(json.dumps(encode_records(rows)))
    assert json.dumps(decode_records(grouped), sort_keys=True) == json.dumps(rows, sort_keys=True)
    assert decode_records(encode_records({RUNS: [{'field': 'untrusted literal'}]})) == {RUNS: [{'field': 'untrusted literal'}]}


@pytest.mark.parametrize('rows', [[], [{'table_id':'A'}, {'table_id':'B'}], [{'raw': 'No table identifier'}]])
def test_record_runs_do_not_expand_small_or_unscoped_data(rows):
    assert encode_record_runs(rows, 'table_id') == encode_records(rows)
