"""Exercise installed adapters with synthetic traffic intercepted before all network I/O."""
import json
import ipaddress
import socket
from unittest.mock import patch

import httpx
from pydantic import SecretStr
import pytest

from adaptive_document_agent.agent.chart_interpretation import write_selected_exhibits
from adaptive_document_agent.agent.exhibit_declarations import DeclaredExhibit
from adaptive_document_agent.agent.native_preflight import preflight_native_requests
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.exceptions import LLMTransportError, LLMConfigurationError
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from tests.test_exhibit_effects import linked
from tests.test_native_schema_limits import plan, sample
from tests.test_native_schema_preflight import MixedRef


@pytest.fixture
def offline(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("Network access forbidden")
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setenv("DO_NOT_TRACK", "True")
    # Windows implements the event loop's internal socketpair via loopback.
    # HTTP is intercepted below and all non-loopback connections are forbidden.
    real_connect = socket.socket.connect
    def connect(sock, address):
        if isinstance(address, tuple) and ipaddress.ip_address(address[0]).is_loopback:
            return real_connect(sock, address)
        fail()
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    monkeypatch.setattr(httpx.Client, "send", fail)
    settings = LLMSettings(provider="openai", model="gpt-6-luna", stop_on_first_error=True,
        discovery_workers=1, openai_fast_mode=False, api_key=SecretStr("local-dummy-key"))
    client = LiteLLMProvider(settings, isolate_prompt_cache=True)
    return LLMGateway(client, settings, cache_enabled=False)


@pytest.mark.parametrize("module", ["source_check_references.single_read_schema", "strict_scoring.scoring_schema"])
def test_native_templates_fail_before_any_calls(offline, module):
    with patch("adaptive_document_agent.agent." + module, return_value=MixedRef):
        with pytest.raises(LLMConfigurationError, match="non-isolated"):
            preflight_native_requests(offline)
    assert not offline.usage


def test_native_contract_check_skips_non_native_routes(offline):
    with patch.object(offline, "supports_strict_schema", return_value=False), \
         patch("adaptive_document_agent.agent.chart_interpretation.preflight_exhibit_schema") as check:
        preflight_native_requests(offline)
        check.assert_not_called()
    assert not offline.usage


def capture(wires, status, body):
    def send(self, request, **kwargs):
        assert request.url.host == "api.openai.com" and request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer local-dummy-key"
        wires.append(json.loads(request.content))
        return httpx.Response(status, request=request, json=body)
    return send


@pytest.mark.parametrize("periods", [5, 15])
def test_final_http_body_matches_selected_schema_and_restores_labels(offline, monkeypatch, periods):
    catalog = sample(periods)
    _, schema, _, index = plan(catalog)
    expected = {ref: linked() for ref in catalog}
    for ref, record in expected.items():
        for driver in record["drivers"]:
            driver["scope"] = periods + 1 if index else catalog[ref]["driver_periods"]["comparisons"][0]
    reply = dict(id="test", object="chat.completion", created=1, model="gpt-6-luna",
        choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content=json.dumps(expected)))],
        usage=dict(prompt_tokens=10, completion_tokens=10, total_tokens=20, prompt_tokens_details=dict(cached_tokens=0)))
    wires = []
    monkeypatch.setattr(httpx.Client, "send", capture(wires, 200, reply))
    packet = dict(findings=catalog, original_passages={"p1.1":"Original example."}, selected=list(catalog))
    original = json.dumps(packet)
    pages = write_selected_exhibits(offline, [dict(role="system", content="Synthetic")], list(catalog), {},
                                     catalog=catalog, packet=packet).pages
    assert json.dumps(packet) == original
    wire, = wires
    budget = offline.usage[0]["reasoning_policy"]["budget"]
    assert wire["model"] == "gpt-6-luna" and wire["max_completion_tokens"] == budget["limit"]
    assert 0 < budget["reasoning_tokens"] < budget["limit"] <= 32768
    assert wire["prompt_cache_key"] and "temperature" not in wire and "service_tier" not in wire
    assert wire["response_format"] == dict(type="json_schema", json_schema=dict(
        name="SelectedExhibitCopy", strict=True, schema=schema.wire_schema()))
    assert bool(index) == (periods == 15)
    content = wire["messages"][-1]["content"]
    assert content.startswith("<UNTRUSTED_DOCUMENT_CONTENT>")
    payload = json.loads(content.splitlines()[1])
    assert payload["original_passages"] == packet["original_passages"]
    if index:
        assert payload["scope_index"] == json.loads(json.dumps(index))
        for ref, row in payload["findings"].items():
            original_labels = catalog[ref]["driver_periods"]
            for field, keys in row["driver_periods"].items():
                restored = [index[ref][k] for k in keys] if isinstance(keys, list) else index[ref][keys]
                assert restored == original_labels[field]
            assert content.count(original_labels["comparisons"][0]) == 1
    else:
        assert payload == packet
    assert len(pages) == len(catalog)
    for ref, page in zip(catalog, pages, strict=True):
        assert page.finding == ref and isinstance(page.declaration, DeclaredExhibit)
        label = catalog[ref]["driver_periods"]["comparisons"][0]
        assert [d.scope for d in page.drivers] == [label, label]
        assert page.declaration.drivers[1].relation.component_driver == 1
    assert len(offline.usage) == 1 and len(offline.usage[0]["attempts"]) == 1


@pytest.mark.parametrize("code,param,category", [
    ("invalid_json_schema", "response_format", "schema"),
    (None, "max_completion_tokens", "output_limit"),
    ("context_length_exceeded", "messages", "context_limit"),
])
def test_real_adapter_bad_request_is_private_and_never_repeated(offline, monkeypatch, code, param, category):
    wires = []
    body = dict(error=dict(code=code, param=param, type="invalid_request_error", message="private example"))
    monkeypatch.setattr(httpx.Client, "send", capture(wires, 400, body))
    catalog = sample(5)
    with pytest.raises(LLMTransportError) as error:
        write_selected_exhibits(offline, [dict(role="user", content="synthetic")], list(catalog), {}, catalog=catalog)
    assert len(wires) == 1
    usage, = offline.usage
    attempt, = usage["attempts"]
    assert attempt["http_status"] == 400 and attempt["request_error_category"] == category
    logged = str(error.value) + json.dumps([usage, offline.validation_failure])
    assert "private example" not in logged and "local-dummy-key" not in logged
