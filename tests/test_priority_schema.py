"""Complete selection reasons must be enforced by the wire contract when supported."""
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.retained_selection_request import selection_request
from adaptive_document_agent.agent.retained_source_authoring_parallel import source_priority_schema
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput, validate_structured_text


def case(count=23, prefix="item-"):
    refs = [prefix + str(i * 3 + 1) for i in range(count)]
    omitted = refs[1:]
    packet = dict(selection_capacity=2,
                  findings=[dict(insight=dict(id=k), selectable=i % 2 == 0) for i, k in enumerate(refs)])
    answer = dict(ordered_insight_ids=refs[:1],
                  related_reading_pages={k: [] if k in omitted else [8, 7] for k in refs},
                  reasons={k: "Secondary context." if k in omitted else "Distinct evidence." for k in refs})
    return packet, answer


def native(packet):
    return source_priority_schema(packet, gateway=NS(supports_strict_schema=lambda stage: stage == "presentation"))


@pytest.mark.parametrize("count", [1, 3, 21, 75])
@pytest.mark.parametrize("prefix", ["f", "finding-"])
def test_closed_contract_covers_ineligible_and_unselected_findings(count, prefix):
    packet, answer = case(count, prefix)
    schema = native(packet)
    assert issubclass(schema, StrictStructuredOutput)
    wire = schema.wire_schema()
    for obj in [wire, *wire["$defs"].values()]:
        assert obj["additionalProperties"] is False
        assert list(obj["properties"]) == obj["required"]
    assert set(wire["required"]) == set(answer)
    for key in ("reasons", "related_reading_pages"):
        name = wire["properties"][key]["$ref"].rsplit("/", 1)[1]
        assert list(answer[key]) == wire["$defs"][name]["required"]
    parsed = validate_structured_text(json.dumps(answer), schema)
    assert parsed.model_dump(by_alias=True, mode="json") == answer
    assert parsed.related_reading_pages.get(answer["ordered_insight_ids"][0]) == [8, 7]


@pytest.mark.parametrize("fault", ["trailing", "gap", "extra", "empty", "blank", "no_hints", "unknown_hint",
                                   "missing_hint", "boolean", "negative", "string", "none", "changed",
                                   "foreign_id", "repeated", "unavailable", "over_budget"])
def test_no_missing_decision_or_manufactured_reading_location(fault):
    packet, raw = case()
    schema = native(packet)
    reasons = raw["reasons"]
    hints = raw["related_reading_pages"]
    ids = list(reasons)
    if fault == "trailing":
        for k in ids[-4:]:
            del reasons[k]
    elif fault == "gap":
        del reasons[ids[3]]
    elif fault == "extra":
        reasons["other"] = "Unrelated."
    elif fault == "empty":
        reasons[ids[-1]] = ""
    elif fault == "blank":
        reasons[ids[-1]] = "  "
    elif fault == "no_hints":
        del raw["related_reading_pages"]
    elif fault == "unknown_hint":
        hints["other"] = [1]
    elif fault == "missing_hint":
        del hints[ids[-1]]
    elif fault in ("boolean", "negative", "string", "none", "changed"):
        hints[ids[0]] = [dict(boolean=True, negative=-4, string="9", none=None, changed=1.4)[fault]]
    else:
        raw["ordered_insight_ids"] = dict(foreign_id=["other"], repeated=[ids[0]] * 2,
                                           unavailable=[ids[1]], over_budget=ids[::2])[fault]
    with pytest.raises(ValidationError):
        schema.model_validate(raw)


def test_duplicate_source_identifiers_fail_before_requesting_a_selection():
    packet, _ = case(4)
    packet["findings"].append(packet["findings"][0])
    with pytest.raises(ValueError, match="unique"):
        native(packet)


def test_duplicate_members_are_rejected_even_when_last_value_would_be_valid():
    packet, raw = case(2)
    value = json.dumps(raw).replace('"reasons": {', '"reasons": {"item-1": "Discard.", ')
    with pytest.raises(ValueError, match="Duplicate"):
        validate_structured_text(value, native(packet))


@pytest.mark.parametrize("route", [None, NS(), NS(supports_strict_schema=lambda stage: False)])
def test_text_adapters_keep_sparse_hints_and_still_reject_missing_reasons(route):
    packet, answer = case()
    schema = source_priority_schema(packet, gateway=route)
    assert not issubclass(schema, StrictStructuredOutput)
    del answer["related_reading_pages"]
    assert schema.model_validate(answer).related_reading_pages == {}
    answer["reasons"].popitem()
    with pytest.raises(ValidationError):
        schema.model_validate(answer)


@pytest.mark.parametrize("stop", [True, False])
@pytest.mark.parametrize("omit", [True, False])
def test_gateway_sends_only_the_closed_contract_and_keeps_request_budget(stop, omit):
    packet, answer = case()
    settings = LLMSettings(provider="openai", model="gpt-5", stop_on_first_error=stop)
    client = LiteLLMProvider(settings)
    gateway = LLMGateway(client, settings, cache_enabled=False)
    schema = source_priority_schema(packet, gateway=gateway)
    prompts = [dict(role="system", content="Review all the findings.")]
    if omit:
        answer["reasons"].popitem()

    def complete(messages, **kwargs):
        assert messages == prompts
        fmt = kwargs["response_format"]
        assert fmt["type"] == "json_schema"
        assert fmt["json_schema"] == dict(name="SourcePrioritySelection", strict=True, schema=schema.wire_schema())
        assert 0 < kwargs["max_tokens"] <= (12000 if stop else 4000)
        return NS(choices=[NS(message=NS(content=json.dumps(answer)), finish_reason="stop")], usage=None)

    with patch.object(client, "_completion", complete):
        if omit:
            with pytest.raises(LLMStructuredOutputError):
                selection_request(gateway, prompts, schema, NS(validation_warnings=[]), 0, max_tokens=4000)
        else:
            selected = selection_request(gateway, prompts, schema, NS(validation_warnings=[]), 0,
                                          max_tokens=4000)
            assert selected.reasons.model_dump(by_alias=True) == answer["reasons"]
    assert [item["operation"] for item in gateway.usage] == ["SourcePrioritySelection"]
