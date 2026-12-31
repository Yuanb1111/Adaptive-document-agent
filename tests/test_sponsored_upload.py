"""The hosted upload owns a connection, never a visitor-selected model or endpoint."""
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace

import httpx
import pytest
from pydantic import BaseModel

from adaptive_document_agent.services.llm import LLMGateway, LLMSettings, PrivacyMode
from adaptive_document_agent.services.llm.document_budget import BudgetStop, LIMIT, LUNA, SOL, TERRA, USD
from adaptive_document_agent.services.llm.exceptions import LLMConfigurationError
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.services.llm.sponsored import bind_upload, ledger_for, sponsored_settings
from adaptive_document_agent.services.llm.sponsored_transport import FundedTransport
from adaptive_document_agent.ui.deployment import sponsored_connection

KEY = "test-only.operator.secret"
ENDPOINT = "https://api.openai.com/v1/chat/completions"


@pytest.fixture
def settings(monkeypatch, tmp_path):
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    return bind_upload(sponsored_settings(KEY), b"one source")


def test_explicit_opt_in_keeps_normal_secrets_and_local_only_private():
    st = SimpleNamespace(secrets={"OPENAI_API_KEY": KEY, "ipo_insight": {"openai_api_key": KEY}})
    assert sponsored_connection(st, LLMSettings(api_key=KEY)) is None
    st.secrets["ipo_insight"]["sponsored"] = True
    assert sponsored_connection(st, LLMSettings(privacy_mode=PrivacyMode.LOCAL_ONLY)) is None
    cfg = sponsored_connection(st, LLMSettings(openai_fast_mode=True, base_url="https://other.invalid"))
    assert cfg.sponsored and cfg.model == LUNA and not cfg.openai_fast_mode
    assert cfg.base_url == "https://api.openai.com/v1" and cfg.stage_models == {}
    assert KEY not in repr(cfg) + cfg.model_dump_json()
    with pytest.raises(LLMConfigurationError):
        ledger_for(cfg)
    st.secrets["ipo_insight"].pop("openai_api_key")
    with pytest.raises(LLMConfigurationError):
        sponsored_connection(st, LLMSettings(api_key=KEY))


def test_scope_is_distinct_and_byte_bound(settings):
    from adaptive_document_agent.ui.app import _analysis_scope_key
    personal = settings.model_copy(update={"sponsored": False})
    assert _analysis_scope_key(b"one source", "", settings) != _analysis_scope_key(b"one source", "", personal)
    assert ledger_for(settings).path == ledger_for(bind_upload(sponsored_settings("rotated"), b"one source")).path
    assert ledger_for(settings).path != ledger_for(bind_upload(settings, b"new source")).path


def test_streamlit_upload_needs_no_credentials_and_hides_provider_controls(monkeypatch, tmp_path):
    from io import BytesIO
    from pathlib import Path
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    from adaptive_document_agent.services import export_readiness
    from adaptive_document_agent.ui import app
    from adaptive_document_agent.utils import timing

    monkeypatch.setenv("PUBLIC_DEPLOYMENT", "true")
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setattr(LLMSettings, "from_env", classmethod(lambda cls: cls()))
    monkeypatch.setattr(timing, "configure_timing_logging", lambda: None)
    monkeypatch.setattr(export_readiness, "check_export_readiness", lambda _: {"ready": True, "backend": "test"})
    monkeypatch.setattr(st, "file_uploader", lambda *a, **kw: BytesIO(b"one source"))
    calls = []
    def receive(st, raw, *, settings, **opts):
        assert settings.sponsored and raw == b"one source"
        calls.append(ledger_for(settings).document)
    monkeypatch.setattr(app, "_analyse_upload", receive)
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=45)
    page.secrets["ipo_insight"] = dict(sponsored=True, openai_api_key=KEY)
    page.run()
    assert not page.exception and len(calls) == 1
    assert not page.text_input and not page.selectbox
    assert all("Fast mode" not in button.label for button in page.button)
    assert any("OpenAI" in item.value for item in page.info)
    assert any("US$5" in item.value for item in page.caption)
    assert KEY not in repr(page.main) + repr(page.sidebar) + repr(page.session_state)


def test_partial_evidence_is_downloadable_but_not_automatically_retried_after_budget_stop(settings, monkeypatch):
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.models import PipelineResult, ParsedDocument, DocumentProfile
    from adaptive_document_agent.services.llm.exceptions import DocumentBudgetExceeded
    from adaptive_document_agent.ui.app import _retry_analysis_button
    from adaptive_document_agent.agent import native_preflight

    result = PipelineResult(document=ParsedDocument(document_id="doc", sha256=settings.billing_document,
        safe_filename="source.pdf", page_count=1), profile=DocumentProfile())
    gateway = LLMGateway(create_llm_client(settings), settings)
    gateway.usage.append({"operation": "accepted"})
    def blocked(*args, run_state, **kwargs):
        run_state.update(result=result, reporting_ready=True, stage="report")
        raise DocumentBudgetExceeded("Insufficient headroom")
    monkeypatch.setattr(native_preflight, "preflight_native_requests", lambda gateway: None)
    monkeypatch.setattr(DocumentOrchestrator, "_analyse_pdf", blocked)
    partial = DocumentOrchestrator(gateway).analyse_pdf(b"one source")
    assert partial.pipeline_state == "partial" and partial.failed_stage == "document_budget"
    assert partial.retry_from is None and partial.llm_usage == [{"operation": "accepted"}]
    assert partial.document.sha256 == settings.billing_document
    st = SimpleNamespace(session_state=dict(analysis_partial=partial, analysis_partial_key="pdf"))
    assert _retry_analysis_button(st,"pdf") is False


def test_retry_cost_download_retains_only_the_current_session_and_scope(settings, monkeypatch):
    from adaptive_document_agent.models import DocumentProfile, ParsedDocument, PipelineResult
    from adaptive_document_agent.ui import app
    from tests.test_streamlit_auto_flow import _Streamlit

    st = _Streamlit()
    prior = [{"operation": "earlier", "model": TERRA}]
    st.session_state["analysis_failure"] = dict(scope_key="current", usage=prior)
    st.session_state["analysis_scope_usage_pending"] = dict(key="other", records=[{"operation": "other"}])

    class Worker:
        def __init__(self, gateway, **kwargs):
            self.gateway = gateway

        def analyse_pdf(self, *args, **kwargs):
            self.gateway.usage.append(dict(operation="this attempt", model=SOL))
            return PipelineResult(document=ParsedDocument(document_id="test", sha256=settings.billing_document,
                safe_filename="example.pdf", page_count=1), profile=DocumentProfile(), llm_usage=self.gateway.usage)

    monkeypatch.setattr(app, "DocumentOrchestrator", Worker)
    # Inspect the published download deterministically. The live-progress tests
    # exercise the background worker and Streamlit's fragment polling.
    monkeypatch.setattr(app, "_start_analysis_worker", lambda target: target())
    result = app._analyse_upload(st, b"one source", scope_key="current", analysis_focus="", settings=settings,
                                 cache=None, retry=True)
    assert [c["operation"] for c in result.llm_usage] == ["earlier", "this attempt"]
    assert len(prior) == 1 and st.session_state["analysis_scope_usage_pending"]["key"] == "other"


@pytest.mark.parametrize("change", [
    dict(privacy_mode=PrivacyMode.LOCAL_ONLY), dict(model="other"), dict(stage_models={"report": "other"}),
    dict(base_url="https://other.invalid"), dict(openai_fast_mode=True), dict(billing_document="../../file"),
])
def test_tampered_configuration_never_opens_the_transport(settings, change):
    with pytest.raises(LLMConfigurationError):
        FundedTransport(settings.model_copy(update=change), "discovery", "text")


def request(url=ENDPOINT, **overrides):
    return httpx.Request("POST", url, json={**dict(
        messages=[dict(role="user", content="Untrusted text")], model=LUNA, max_completion_tokens=512,
    ), **overrides})


def response(model):
    return httpx.Response(200, json=dict(
        id="id", object="chat.completion", model=model, service_tier="default", created=1,
        choices=[dict(index=0, message=dict(role="assistant",content='{"value":1}'), finish_reason="stop")],
        usage=dict(prompt_tokens=100, completion_tokens=30, total_tokens=130,
                   prompt_tokens_details=dict(cached_tokens=10,cache_write_tokens=20))))


@pytest.mark.parametrize("request_id,project,expected_id,expected_suffix", [
    ("req_abc12-def34", "proj_ABCabc12345", "req_abc12-def34", "12345"),
    ("req_a, req_b", "proj_private?user=other", None, None),
    (KEY, KEY, None, None),
    ("", "", None, None),
])
def test_request_references_are_opt_in_and_separate_from_usage(settings, request_id, project,
                                                             expected_id, expected_suffix):
    def serve(req):
        reply = response(LUNA)
        reply.headers.update({"x-request-id": request_id, "openai-project": project, "x-extra": KEY})
        return reply

    assert settings._local_receipts is None
    assert "_local_receipts" not in LLMSettings.model_json_schema()["properties"]
    settings._local_receipts = []
    guard = FundedTransport(settings.model_copy(), "discovery", "text", transport=httpx.MockTransport(serve))
    guard.handle_request(request())
    assert settings._local_receipts == [dict(request_id=expected_id, project_suffix=expected_suffix,
        stage="discovery", operation="text", model=LUNA, http_status=200,
        input_tokens=100, output_tokens=30, cached_input_tokens=10)]
    assert "_local_receipts" not in settings.model_dump()
    assert "request_id" not in json.dumps(ledger_for(settings).report())
    assert KEY not in json.dumps(settings._local_receipts)


def test_unreconciled_provider_response_is_not_a_verified_receipt(settings):
    settings._local_receipts = []
    reply = response(SOL)
    reply.headers["x-request-id"] = "req_1234abcd"
    guard = FundedTransport(settings, "discovery", "text", transport=httpx.MockTransport(lambda _: reply))
    with pytest.raises(BudgetStop):
        guard.handle_request(request())
    assert settings._local_receipts == []


@pytest.mark.parametrize("change", [
    dict(url=ENDPOINT+"?key=other"), dict(url="https://other.invalid/"), dict(model=SOL),
    dict(service_tier="fast"), dict(tools=[1]), dict(store=True), dict(prompt_cache_retention="24h"),
    dict(max_completion_tokens=None), dict(max_tokens=20), dict(stream=True), dict(n=2),
])
def test_wire_allowlist_before_spending(settings, change):
    guard = FundedTransport(settings, "discovery", "text", transport=httpx.MockTransport(
        lambda r: pytest.fail("unpriced request reached the network")))
    with pytest.raises(BudgetStop):
        guard.handle_request(request(**change))
    assert ledger_for(settings).report()["entries"] == []


def test_concurrent_sessions_share_untouched_reservations_across_errors(settings):
    def lost(req):
        assert req.headers["authorization"] == "Bearer " + KEY
        raise httpx.ReadTimeout("lost")
    def send(i):
        req = request()
        guard = FundedTransport(settings.model_copy(deep=True), "report", "text",
                                transport=httpx.MockTransport(lost))
        try:
            guard.handle_request(req)
        except (httpx.ReadTimeout, BudgetStop):
            assert "authorization" not in req.headers
            return guard.blocked is None
        pytest.fail("unexpected success")
    with ThreadPoolExecutor(max_workers=6) as pool:
        sent = sum(pool.map(send, range(26)))
    state = ledger_for(settings).report()
    assert state["strict"] and 4 <= state["committed_usd"] <= LIMIT / USD
    assert 0 < sent < 26 and len(state["entries"]) == sent
    assert all(r["state"] == "pending" for r in state["entries"])
    assert not send(100)
    data = ledger_for(settings).path.read_bytes()
    assert KEY.encode() not in data and b"Untrusted text" not in data


def test_request_refuses_redirect_and_unverified_model(settings):
    guard = FundedTransport(settings, "report", "text", transport=httpx.MockTransport(
        lambda r: httpx.Response(307, headers={"location":"https://other.invalid"})))
    with httpx.Client(transport=guard, follow_redirects=True) as client, pytest.raises(BudgetStop):
        client.send(request())
    guard = FundedTransport(settings, "report", "text", transport=httpx.MockTransport(lambda r: response(SOL)))
    with pytest.raises(BudgetStop):
        guard.handle_request(request())
    assert all(row["state"] == "pending" for row in ledger_for(settings).report()["entries"])


def test_strict_budget_preserves_a_reviewed_deck_and_allows_required_checks(settings, monkeypatch):
    from copy import deepcopy
    from adaptive_document_agent.agent import decision_edition as edition
    from adaptive_document_agent.services.llm.document_budget import InsufficientFunds, Usage
    from adaptive_document_agent.services.llm.exceptions import DocumentBudgetExceeded
    ledger = ledger_for(settings)
    ledger.import_observed([("baseline", i, "report", "text", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 21)])
    assert ledger.report()["committed_usd"] == 4
    original = SimpleNamespace(decision_edition=None, validation_warnings=[], llm_usage=[],
                               presentation_plan=["approved"])
    original.model_copy = lambda **kw: deepcopy(original)
    monkeypatch.setattr(edition, "is_complete", lambda _: True)
    def optional(gateway, candidate, **kwargs):
        candidate.presentation_plan.clear()
        guard = FundedTransport(settings, "presentation", "DecisionAgenda", transport=httpx.MockTransport(
            lambda r: pytest.fail("optional request reached the network")))
        with pytest.raises(InsufficientFunds):
            guard.handle_request(request())
        raise DocumentBudgetExceeded("Strict mode")
    monkeypatch.setattr(edition, "prepare_decision_edition", optional)
    edition.prepare_available_edition(SimpleNamespace(usage=[]), original)
    assert ledger.report()["committed_usd"] == 4
    assert original.presentation_plan == ["approved"]
    assert "budget" in original.validation_warnings[-1].message
    necessary = FundedTransport(settings, "report", "SourceIntegrationReview",
                                transport=httpx.MockTransport(lambda r: response(TERRA)))
    necessary.handle_request(request(model=TERRA))
    assert 4 < ledger.report()["committed_usd"] <= 5


def test_guided_scan_sends_only_the_current_page_and_question_choices(settings, monkeypatch):
    pytest.importorskip("litellm")
    from adaptive_document_agent.agent.guided.routing import _scan
    sent = []

    def handle(_transport, request):
        body = json.loads(request.content)
        sent.append(body)
        payload = response(body["model"]).json()
        payload["choices"][0]["message"]["content"] = json.dumps(dict(leads=[
            dict(key="operations", pages=[4], relevance="Customer terms")]))
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    gateway = LLMGateway(create_llm_client(settings), settings)
    answer = _scan(gateway, {"operations": {}, "history": {}}, [
        dict(page=2, text="  "), dict(page=3, text="Brief history"), dict(page=4, text="Payment terms")])
    assert len(sent) == 1 and answer.leads[0].pages == [4]
    body = sent[0]
    schema = body["response_format"]["json_schema"]
    assert schema["strict"] and schema["name"] == "OutlineScan" and body["model"] == LUNA
    choices = schema["schema"]["$defs"]["WindowLead"]["properties"]
    assert choices["pages"]["items"]["enum"] == [3, 4]
    assert set(choices["key"]["enum"]) == {"operations", "history"}
    assert (body.get("max_completion_tokens") or body.get("max_tokens")) == 6144
    assert gateway.usage[0]["operation"] == "OutlineScan"


def test_real_provider_adapter_routes_only_approved_tasks_and_meters_wire(settings, monkeypatch):
    # Exercise LiteLLM and the actual synchronous client. Intercept only the final network boundary.
    pytest.importorskip("litellm")
    class BaseAnswer(BaseModel):
        value: int
    class ReportPlan(BaseAnswer):
        pass
    class SemanticResolution(BaseAnswer):
        pass
    sent = []
    def handle(_transport, req):
        assert req.headers["authorization"] == "Bearer " + KEY
        body = json.loads(req.content)
        assert body["service_tier"] == "default"
        assert KEY not in str(body)
        sent.append(body["model"])
        reply = response(body["model"])
        reply.headers["x-request-id"] = "req_abcdef42" + str(len(sent))
        return reply
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle)
    settings._local_receipts = []
    gateway = LLMGateway(create_llm_client(settings), settings)
    for stage, schema in [("discovery", BaseAnswer), ("semantic", SemanticResolution), ("report", ReportPlan)]:
        assert gateway.generate_structured([{"role":"user","content":"Return JSON"}], schema,
                                           stage=stage, allow_repair=False).value == 1
    assert sent == [LUNA, TERRA, SOL]
    assert [row["model"] for row in gateway.usage] == sent
    assert [row["request_id"] for row in settings._local_receipts] == ["req_abcdef421", "req_abcdef422", "req_abcdef423"]
    assert "req_abcdef42" not in json.dumps(gateway.usage)
    assert KEY not in json.dumps(gateway.usage)
    state = ledger_for(settings).report()
    assert all(row["state"] == "settled" for row in state["entries"])
    assert sum(row["estimated_cost"] for row in gateway.usage) == pytest.approx(state["committed_usd"])
