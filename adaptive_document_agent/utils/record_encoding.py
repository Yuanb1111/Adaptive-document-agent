"""Lossless column encoding for repeated structured evidence records."""
import json
from itertools import groupby

TABLE = '$record_table'
LITERAL = '$literal_object'
RUNS = '$record_runs'
AXES = '$layout_axes'
AXIS_INSTRUCTIONS = (' In layout_lines, a $layout_axes object stores sorted x and y coordinates in PDF points. '
    'Its rows are [literal text, left x index, right x index, top y index]. All indices start at zero. '
    'Equal indices on an axis mean exactly equal positions, and smaller indices mean further left or higher. '
    'Look up each index on its own axis for the exact PDF coordinate.')
INSTRUCTIONS = ('Evidence uses lossless column encoding: {"$record_table":{"columns":[...],'
    '"rows":[...]}} represents an array of records; match each row cell to its column name. '
    'An optional constants object supplies identical fields inherited by EVERY row; '
    'columns lists only the varying fields. Nested cells use the same encoding. '
    '{"$literal_object":[[key,value],...]} escapes a literal '
    'object with reserved keys. All values, nulls, row ordering and geometry are unchanged.')
RUN_INSTRUCTIONS = (' A $record_runs array contains consecutive groups from the same original record list. '
    'Read each group in order, applying its own column names and constants. The groups concatenate '
    'in their displayed order; row IDs keep their original meanings across all groups.')


def _size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')))


def encode_records(value):
    if isinstance(value, dict):
        if set(value) in ({TABLE}, {LITERAL}, {RUNS}, {AXES}):
            return {LITERAL: [[k, encode_records(v)] for k, v in value.items()]}
        return {k: encode_records(v) for k, v in value.items()}
    if not isinstance(value, list):
        return value
    encoded = [encode_records(v) for v in value]
    if len(value) < 2 or not all(isinstance(v, dict) for v in value):
        return encoded
    columns = list(value[0])
    if not columns or any(set(v) != set(columns) for v in value):
        return encoded
    table = {TABLE: dict(columns=columns,
        rows=[[encode_records(v[k]) for k in columns] for v in value])}
    # JSON identity keeps bool/int/float distinctions, including nested values.
    signature = lambda cell: json.dumps(cell, ensure_ascii=False, sort_keys=True)
    constants = {key: value[0][key] for key in columns
                 if len({signature(row[key]) for row in value}) == 1}
    varying = [key for key in columns if key not in constants]
    factored = {TABLE: dict(columns=varying, constants=encode_records(constants),
        rows=[[encode_records(row[key]) for key in varying] for row in value])}
    return min((encoded, table, factored), key=_size)


def encode_record_runs(rows, key):
    """Factor consecutive source-table records only when the entire wire value shrinks."""
    plain = encode_records(rows)
    if not isinstance(rows, list) or not all(isinstance(row, dict) and key in row for row in rows):
        return plain
    runs = [list(group) for _, group in groupby(rows, key=lambda row: row[key])]
    if len(runs) < 2:
        return plain
    grouped = {RUNS: [encode_records(run) for run in runs]}
    return grouped if _size(grouped) < _size(plain) else plain


def decode_records(value):
    """Used by offline verification; the wire format is explicitly self-describing."""
    if isinstance(value, list):
        return [decode_records(v) for v in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {LITERAL}:
        return {k: decode_records(v) for k, v in value[LITERAL]}
    if set(value) == {AXES}:
        axes = value[AXES]
        return [[text, axes['x'][left], axes['x'][right], axes['y'][top]]
                for text, left, right, top in axes['rows']]
    if set(value) == {RUNS}:
        rows = []
        for group in value[RUNS]:
            decoded = decode_records(group)
            if not isinstance(decoded, list) or not all(isinstance(row, dict) for row in decoded):
                raise ValueError('Each record run must decode to a list of records.')
            rows.extend(decoded)
        return rows
    if set(value) == {TABLE}:
        table = value[TABLE]
        constants = decode_records(table.get('constants', {}))
        return [{**constants, **dict(zip(table['columns'], (decode_records(v) for v in row), strict=True))}
                for row in table['rows']]
    return {k: decode_records(v) for k, v in value.items()}
