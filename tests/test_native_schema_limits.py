"""Bounds are measured on serialized declarations, not on individual slide fragments."""
from itertools import combinations
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.exhibit_request import exhibit_schema, native_exhibit_request, restore_exhibit_scopes
from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.chart_interpretation import ChartInterpretation
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_declarations import declared_schema
from adaptive_document_agent.services.llm.exceptions import LLMConfigurationError
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from tests.test_exhibit_effects import SOURCES, linked
from tests.test_native_schema_preflight import MixedRef, offline_gateway
from tests.test_topic_coverage_review import _observation


def obj(**fields):
    return dict(type="object", additionalProperties=False, properties=fields, required=list(fields))


def size(schema):
    stats = inspect_schema(schema)
    stats.require_capacity()
    return stats


def test_capacity_is_checked_across_fields_and_definitions():
    one = {"enum":list(range(500))}
    doc = obj(a=one, b={"$ref":"#/$defs/B"}, c={"$ref":"#/$defs/B"})
    doc["$defs"] = {"B":obj(z={"enum":list(range(500))})}
    valid = size(doc)
    assert (valid.enum_values, valid.properties, valid.levels) == (1000, 4, 2)
    one["enum"].append(501)
    with pytest.raises(LLMConfigurationError, match="capacity"):
        size(doc)


def test_schema_name_and_long_enum_limits_include_const():
    assert size(obj(f={"const":"a"*119999})).name_characters == 120000
    with pytest.raises(LLMConfigurationError):
        size(obj(f={"const":"a"*120000}))
    values = [str(i).zfill(60) for i in range(250)]
    assert size(obj(f={"enum":values})).enum_values == 250
    with pytest.raises(LLMConfigurationError):
        size(obj(f={"enum":[*values, "z"]}))


def test_depth_follows_definitions_without_expanding_recursive_types_forever():
    data = obj(body={"$ref":"#/$defs/Child"})
    child = obj(next={"anyOf":[{"$ref":"#/$defs/Child"}, {"type":"null"}]})
    data["$defs"] = {"Child":child}
    assert size(data).levels == 2
    for _ in range(8):
        child = obj(child=child)
    data["$defs"]["Child"] = child
    assert size(data).levels == 10
    data["$defs"]["Child"] = obj(child=child)
    with pytest.raises(LLMConfigurationError):
        size(data)


@pytest.mark.parametrize("bad", [
    {"anyOf":[{"type":"string"}]}, {"type":"array","items":{}},
    obj(child={"$ref":"#/$defs/nope"}), obj(a={"$ref":"#", "description":"annotation"}),
    obj(child={"anyOf":[{"type":"object", "properties":{}}]}),
    obj(children={"type":"array","items":{"oneOf":[{"type":"number"}]}}),
    obj(key={"if":{}, "then":{}}), obj(value={"allOf":[{"type":"string"}]}),
    dict(obj(required_field={"type":"string"}), required=[]),
])
def test_malformed_contracts_fail_without_contacting_a_provider(bad):
    with pytest.raises(LLMConfigurationError):
        size(bad)


def test_invalid_contract_is_rejected_before_a_cache_lookup():
    gateway = offline_gateway()
    with patch.object(gateway, "cache") as cache:
        gateway.cache_enabled = True
        with pytest.raises(LLMConfigurationError, match="non-isolated"):
            gateway.generate_structured([], MixedRef, stage="presentation")
        cache.get_model.assert_not_called()


def sample(period_count=15):
    catalog = {}
    for n in range(8):
        single = [f"FY{1900+n*20+i}" for i in range(period_count)]
        catalog[f"f{n+1}"] = dict(rows=[], driver_periods=dict(
            single_periods=single, comparisons=[f"{a} to {b}" for a,b in combinations(single,2)],
            standalone_only=[], context_only="the reported measure"))
    return catalog


def plan(catalog):
    models = {k:declared_schema(k, row["driver_periods"]) for k,row in catalog.items()}
    schema, prompt, index = native_exhibit_request(models, catalog, [])
    return models, schema, prompt, index


def test_scope_positions_retain_every_choice_and_do_not_mix_exhibits():
    catalog = sample()
    models, schema, prompt, index = plan(catalog)
    expanded = exhibit_schema(models, True)
    assert inspect_schema(expanded.model_json_schema()).enum_values > 1000
    assert inspect_schema(schema.wire_schema()).enum_values < 1000
    assert prompt[-1]["role"] == "user" and "UNTRUSTED_DOCUMENT_CONTENT" in prompt[-1]["content"]
    for ref, row in catalog.items():
        periods = row["driver_periods"]
        expected = periods["single_periods"] + periods["comparisons"] + [periods["context_only"]]
        assert list(index[ref].values()) == expected
        assert len(index[ref]) == 121
        for key in (1, 16, 120, 121):
            data = linked()
            for driver in data["drivers"]:
                driver["scope"] = key
            page = schema.model_fields[ref].annotation.model_validate(data)
            restored = restore_exhibit_scopes(page, models[ref], index[ref])
            assert [d.scope for d in restored.drivers] == [expected[key-1]] * 2
            assert page.model_dump() == data
            assert restored.drivers[1].relation.component_driver == 1
    assert index["f1"][16] != index["f2"][16]


@pytest.mark.parametrize("invalid", [True, -1, 0, 122, 1.0, "1"])
def test_no_coercion_or_out_of_bounds_positions(invalid):
    _, schema, _, _ = plan(sample())
    data = linked()
    data["drivers"][0]["scope"] = invalid
    data["drivers"][1]["scope"] = invalid
    with pytest.raises(ValueError):
        schema.model_fields["f1"].annotation.model_validate(data)


def test_small_scopes_keep_literal_periods_without_extra_messages():
    models, schema, prompt, index = plan(sample(5))
    assert not index and not prompt
    assert schema.wire_schema() == exhibit_schema(models, True).model_json_schema()


def test_indexed_driver_reaches_exact_rows_and_own_citations_even_with_identical_years():
    catalog, endpoints = {}, {}
    for n in range(8):
        ref = f"f{n+1}"
        rows = [_observation(ref, f"FY{2000+j}", n*100+j, page=6) for j in range(15)]
        result = NS(observations=rows, document=NS(pages=[]))
        periods = driver_periods(result, [o.id for o in rows], evidence=endpoints.setdefault(ref, {}))
        catalog[ref] = dict(rows=rows, driver_periods=periods)
    models, schema, _, index = plan(catalog)
    assert len(index) == len(catalog)
    source = ExhibitPassages(SOURCES)
    for ref, entry in catalog.items():
        data = linked()
        for driver in data["drivers"]:
            driver["scope"] = 16
        reply = schema.model_fields[ref].annotation.model_validate(data)
        author = restore_exhibit_scopes(reply, models[ref], index[ref])
        item = ChartInterpretation(finding=ref, **author.copy_fields())
        facts = compile_exhibit(item, source, entry["driver_periods"], endpoints[ref])
        component, effect = facts.explanations
        assert component.scope == effect.scope == "FY2000 to FY2001"
        assert effect.component_driver == 1
        assert (component.evidence[0].page, effect.evidence[0].page) == (6, 7)
        pair, = facts.coordinates[effect.scope]
        assert pair.rows == tuple(o.id for o in entry["rows"][:2])
        assert all(o.raw_value == str(int(o.value)) for o in entry["rows"])
        assert all(driver.scope == effect.scope for driver in facts.drivers)
