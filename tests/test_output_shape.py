"""The visible JSON estimate is independent of document type and provider."""

from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest
from pydantic import Field

from adaptive_document_agent.services.llm.output_shape import measure_output
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput


def _object(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def _size(schema):
    return measure_output(schema).visible_tokens


def test_text_has_no_json_reserve_and_result_is_immutable():
    shape = measure_output(None)
    assert shape.visible_tokens == 0
    assert not shape.limited
    with pytest.raises(FrozenInstanceError):
        shape.visible_tokens = 1


def test_native_wire_schema_counts_fields_without_mutating_it():
    class Row(StrictStructuredOutput):
        flag: bool
        note: str | None

    class Reply(StrictStructuredOutput):
        rows: list[Row] = Field(min_length=2, max_length=5)

    schema = Reply.wire_schema()
    original = deepcopy(schema)
    result = measure_output(schema)
    assert result == measure_output(deepcopy(schema)) and schema == original
    assert result.visible_tokens > 2 * _size(Row.wire_schema())
    assert not result.limited


def test_equivalent_shapes_ignore_private_literals_order_and_schema_annotations():
    one = _object(hidden={"enum": ["secret", "name"]}, flag={"type": "boolean"})
    two = _object(tags={"type": "boolean"}, opaque={"enum": ["keys", "revoke"]})
    one.update(title="private_title", description="private_description", examples=["confidential"])
    shape = measure_output(one)
    assert shape == measure_output(two)
    assert len(bytes.fromhex(shape.fingerprint)) == 32
    assert all(s not in repr(shape) for s in ("private", "secret", "hidden", "name", "confidential"))


def test_same_estimate_for_an_inline_definition_and_repeated_escaped_pointers():
    member = _object(code={"type": "integer"}, value={"type": "string", "minLength": 30})
    reference = {"$ref": "#/$defs/a~1b~0c"}
    copies = _object(first=deepcopy(member), other=deepcopy(member))
    linked = _object(first=reference, other=reference)
    linked["$defs"] = {"a/b~c": member, "ignored": {"type": "string", "minLength": 9000}}
    assert measure_output(copies) == measure_output(linked)
    assert _size(copies) > 2 * _size(member)


def test_required_optional_and_arbitrary_keys_affect_estimate():
    value = {"type": "string"}
    required = _object(field=value)
    optional = dict(required, required=[])
    assert _size(required) > _size(optional) > _size(_object())
    assert _size(_object(a=value)) < _size(_object(an_explicitly_long_key=value))
    assert _size({"type": "object", "additionalProperties": value}) > _size(_object())


def test_dictionary_width_tracks_minimum_and_maximum_cardinality():
    mapping = {"type": "object", "additionalProperties": {"type": "string"}}
    assert _size(dict(mapping, maxProperties=1)) < _size(mapping) < _size(dict(mapping, minProperties=50))


def test_local_pointers_can_address_a_position_in_a_tuple():
    schema = _object(pair={"type": "array", "prefixItems": [{"type": "number"}], "items": False},
                     same={"$ref": "#/properties/pair/prefixItems/0"})
    direct = deepcopy(schema)
    direct["properties"]["same"] = {"type": "number"}
    assert measure_output(direct) == measure_output(schema)


def test_enum_cost_is_for_one_answer_value():
    small = {"const": "abc"}
    assert _size({"enum": ["abc", "def"] * 100}) == _size(small)
    assert _size({"enum": ["abc", "a longer value"]}) > _size(small)
    assert _size({"const": "中文值"}) > _size(small)


def test_minimum_string_length_and_loose_maximum_are_distinct():
    short = {"type": "string", "maxLength": 20}
    long = {"type": "string", "maxLength": 2000}
    fixed = dict(long, minLength=2000)
    assert _size(short) < _size(long) < _size(fixed)
    assert _size({"type": "string", "minLength": 2000}) >= 2000 / 3


@pytest.mark.parametrize("key", ["oneOf", "anyOf"])
def test_choices_do_not_multiply_alternatives_or_discard_nullable_payloads(key):
    small = {"type": "boolean"}
    large = _object(note={"type": "string"})
    assert _size(small) < _size({key: [small, large]}) < _size(large)
    assert _size({key: [large, {"type": "null"}]}) == _size(large)
    assert measure_output({key: [large, small]}) == measure_output({key: [small, large]})
    assert _size({"type": ["string", "null"]}) == _size({"type": "string"})


def test_conjunctive_subschemas_account_for_each_group_of_properties():
    one = _object(a={"type": "integer"})
    two = _object(b={"type": "number"})
    assert _size({"allOf": [one, two]}) >= _size(one) + _size(two)
    assert _size(dict(one, allOf=[two])) > _size(one)


def test_loose_cardinality_scales_sublinearly_and_mandatory_cardinality_is_respected():
    row = _object(index={"type": "integer"}, detail={"type": "string"})
    schema = {"type": "array", "items": row}
    assert _size(dict(schema, maxItems=0)) < _size(dict(schema, maxItems=1))
    loose = _size(dict(schema, maxItems=64))
    fixed = _size(dict(schema, minItems=64, maxItems=64))
    assert _size(dict(schema, maxItems=2)) < loose < fixed
    assert fixed >= 64 * _size(row)
    assert _size(dict(schema, minItems=64)) >= 64 * _size(row)


def test_position_specific_tuple_schema_and_extra_items():
    entries = [{"type": "string"}, {"type": "boolean"}]
    pair = {"type": "array", "prefixItems": entries, "items": False}
    longer = dict(pair, items={"type": "number"}, minItems=4)
    assert _size(longer) > _size(pair) > sum(map(_size, entries))


def test_recursion_terminates_with_other_fields_still_counted():
    schema = _object(next={"$ref": "#"})
    extended = _object(next={"$ref": "#"}, field={"type": "integer"})
    assert measure_output(schema).limited
    assert _size(extended) > _size(schema)
    in_memory = _object()
    in_memory["properties"]["loop"] = in_memory
    assert measure_output(in_memory).limited


def test_shared_recursive_definitions_are_independent_of_traversal_order():
    a, b = {"$ref": "#/$defs/a"}, {"$ref": "#/$defs/b"}
    definitions = {"a": _object(next=b, score={"type": "number"}), "b": _object(next=a)}
    first, second = _object(aa=a, bb=b), _object(bb=b, aa=a)
    first["$defs"] = second["$defs"] = definitions
    assert measure_output(first) == measure_output(second)


@pytest.mark.parametrize("schema", [
    {"$ref": "#/$defs/unknown"}, {"$ref": "https://example.invalid/schema"},
    {"$ref": "file:///missing.json"}, {"type": "unrecognized"}, {"type": ["null", {}]},
    {"type": "object", "properties": []}, {"type": "array", "items": "broken"},
    {"anyOf": [None, []]}, {"type": "string", "minLength": -1}, {"enum": [{"nested": True}]}, {},
])
def test_unknown_or_malformed_nodes_are_locally_bounded(schema):
    result = measure_output(schema)
    assert result.limited and 0 < result.visible_tokens <= 1_000_000


def test_oversized_inputs_have_bounded_cost_and_do_not_poison_later_requests():
    leaf = {"type": "integer"}
    before = measure_output(leaf)
    nested = leaf
    for _ in range(2000):
        nested = {"type": "array", "items": nested}
    for schema in (nested, {"anyOf": [leaf] * 100_000},
                   {"type": "array", "minItems": 10**1000, "items": leaf}):
        answer = measure_output(schema)
        assert answer.limited and 0 < answer.visible_tokens <= 1_000_000
    assert measure_output(leaf) == before
