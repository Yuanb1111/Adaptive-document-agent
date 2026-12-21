"""Validate native contracts without model calls or access to a real document."""
import json
from types import ModuleType
from unittest.mock import patch
import sys

from pydantic import Field, SecretStr, create_model
import pytest

from adaptive_document_agent.agent.chart_interpretation import _exhibit_schema, preflight_exhibit_schema
from adaptive_document_agent.agent.exhibit_declarations import declared_schema
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.exceptions import LLMConfigurationError, LLMTransportError
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.llm.usage import attempt_metadata, request_error_category


class Detail(StrictStructuredOutput):
    content: str


class MixedRef(StrictStructuredOutput):
    detail: Detail = Field(description="Annotation next to a reference")


def offline_gateway():
    settings = LLMSettings(provider="openai", model="gpt-6-luna", stop_on_first_error=True,
                           api_key=SecretStr("dummy-test-key"))
    return LLMGateway(LiteLLMProvider(settings), settings, cache_enabled=False)


def test_startup_detects_unsupported_reference_before_ingestion_or_payment():
    client = offline_gateway()
    pipeline = DocumentOrchestrator(client)
    with patch("adaptive_document_agent.agent.chart_interpretation.declared_schema", return_value=MixedRef), \
         patch.object(client.client, "_completion") as network, patch.object(pipeline, "_analyse_pdf") as ingest:
        with pytest.raises(LLMConfigurationError, match="non-isolated"):
            pipeline.analyse_pdf(b"never read")
        network.assert_not_called()
        ingest.assert_not_called()
    assert client.usage == []


def test_transport_rechecks_the_actual_dynamic_model():
    client = offline_gateway()
    with patch.object(client.client, "_completion") as network:
        with pytest.raises(LLMConfigurationError, match="non-isolated"):
            client.generate_structured([], MixedRef, stage="presentation")
        network.assert_not_called()


@pytest.mark.parametrize("count", [1, 4, 8])
def test_whole_exhibit_schema_matches_official_sdk_without_normalization(count):
    preflight_exhibit_schema()
    fields = {}
    for i in range(count):
        name = f"f{i+1}"
        choices = dict(single_periods=["A","B"], comparisons=["A to B"], context_only="the reported measure")
        fields[name] = declared_schema(name, choices)
    model = _exhibit_schema(fields, native=True)
    schema = model.wire_schema()
    assert list(schema["properties"]) == list(fields)
    for name in fields:
        driver = schema["$defs"]["BoundDriver_" + name]["properties"]
        assert driver["wording"] == {"$ref":"#/$defs/FullWording"}
        assert "Wording" not in schema["$defs"]
        assert set(schema["$defs"]["FullWording"]["required"]) == {"body", "mention", "link"}
        relations = driver["relation"]["anyOf"]
        assert len(relations) == 4
        assert {part["$ref"] for part in relations if "$ref" in part} == {
            "#/$defs/WiderEffect", "#/$defs/OperatingCause", "#/$defs/ComponentMembership"}
        assert "#/$defs/ExcludedMeasure" in {
            item.get("$ref") for item in schema["$defs"]["Qualification"]["properties"]["modifiers"]["items"]["anyOf"]}
        assert "reported_cause" in relations[0]["enum"]
    # The SDK is used as an independent, local check. No client is created.
    sdk = pytest.importorskip("openai.lib._pydantic")
    assert schema == sdk.to_strict_json_schema(model)


def test_schema_walks_array_and_union_references():
    model = create_model("Nested", __base__=StrictStructuredOutput, items=(list[MixedRef | str], ...))
    with pytest.raises(LLMConfigurationError, match="non-isolated"):
        model.wire_schema()


@pytest.mark.parametrize("code,param,expected", [
    ("invalid_json_schema", "private.path", "schema"),
    ("context_length_exceeded", None, "context_limit"),
    (None, "max_completion_tokens", "output_limit"),
    (None, "response_format.private.path", "response_format"),
    ("private.code", "private.param", None),
])
def test_400_is_classified_without_logging_private_data_or_retry(monkeypatch, code, param, expected):
    gateway = offline_gateway()
    attempts = []
    def complete(**kwargs):
        attempts.append(1)
        exc = ValueError("private raw message")
        exc.status_code = 400
        exc.body = {"error":dict(message="private source text", code=code, param=param)}
        raise exc
    fake = ModuleType("litellm")
    fake.completion = complete
    monkeypatch.setitem(sys.modules, "litellm", fake)
    with pytest.raises(LLMTransportError):
        gateway.generate_structured([], Detail, stage="presentation")
    assert len(attempts) == 1
    row, = gateway.usage
    attempt, = row["attempts"]
    assert attempt["http_status"] == 400
    assert attempt.get("request_error_category") == expected
    assert "private" not in json.dumps(row)
    assert attempt_metadata([dict(request_error_category="private")]) == [{}]


def test_bad_error_body_cannot_expose_raw_response():
    exc = ValueError("private error")
    exc.body = {"error":["private text"]}
    assert request_error_category(exc) is None
