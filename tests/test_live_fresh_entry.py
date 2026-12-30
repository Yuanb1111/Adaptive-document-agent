"""Fresh live-driver entry never loads saved analysis or calls resume twice."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from adaptive_document_agent.models import PipelineResult,ParsedDocument,DocumentProfile
from adaptive_document_agent.services.llm import LLMSettings,ProviderName,MockLLMClient
from scripts import run_live_checkpoint as live


def test_guided_diagnostic_survives_interruption_without_logging_the_input_or_creating_an_approval(
        tmp_path, monkeypatch):
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.models.outline import OutlineSourceReview

    pdf = tmp_path / "input.pdf"
    pdf.write_bytes(b"%PDF synthetic")
    args = SimpleNamespace(fresh=True, checkpoint=None, pdf=pdf, provider="openai", model="gpt-6-luna",
                           env=tmp_path / "unused", output=tmp_path / "run", analysis_timeout_seconds=900,
                           skip_probe=True, export_pptx=True, report_outline="investment-review")
    monkeypatch.setattr(live, "settings_for", lambda *a: LLMSettings(provider="mock", model="mock"))
    monkeypatch.setattr(live, "create_llm_client", lambda *a: MockLLMClient())
    review = OutlineSourceReview(verdicts=[dict(key="terms", accepted=False, reason="Check the unit.")])
    monkeypatch.setattr(live.LLMGateway, "generate_structured", lambda *a, **kw: review)

    def interrupted(self, *a, **kw):
        self.gateway.generate_structured([dict(role="user", content="do not journal the packet")],
                                         OutlineSourceReview, stage="report")
        raise ValueError("Stopped before revision")

    monkeypatch.setattr(DocumentOrchestrator, "analyse_pdf", interrupted)
    outcome = live.run(args)
    assert outcome["status"] == "failed" and not outcome["complete"]
    journal, = args.output.glob("guided-review-*.json")
    assert json.loads(journal.read_bytes()) == dict(operation="OutlineSourceReview", completed_calls=0,
                                                    verdicts=review.model_dump()["verdicts"])
    assert not (args.output / "analysis_data.json").exists()
    assert not list(args.output.glob("*.pptx"))


@pytest.mark.parametrize("override", [
    dict(privacy_mode="local_only"), dict(provider="openai_compatible"),
    dict(base_url="https://example.invalid/v1"), dict(openai_fast_mode=True),
    dict(model="other"), dict(stage_models={"report": "other"}), dict(api_key=None),
])
def test_sponsored_live_run_rejects_conflicting_settings(override):
    config = dict(provider="openai", model="gpt-6-luna", api_key="test-only")
    with pytest.raises(ValueError):
        live.sponsored_upload(LLMSettings(**{**config, **override}), b"pdf")


def test_sponsored_entry_binds_pdf_and_uses_upload_model_and_slide_policies(tmp_path, monkeypatch):
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.services.llm.sponsored import LUNA, TERRA, SOL, ledger_for
    from adaptive_document_agent.services.presentation_requirements import fixed_presentation_budget
    pdf = tmp_path / "input.pdf"
    pdf.write_bytes(b"%PDF test document")
    args = SimpleNamespace(fresh=True, checkpoint=None, pdf=pdf, sponsored=True,
        provider="openai", model=LUNA, env=tmp_path / "unused", output=tmp_path / "result",
        analysis_timeout_seconds=2700, skip_probe=True, export_pptx=False, workers=1)
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path / "ledger"))
    monkeypatch.setattr(live, "settings_for", lambda *a: LLMSettings(
        provider="openai", model=LUNA, api_key="test-only"))
    monkeypatch.setattr(live, "create_llm_client", lambda settings: MockLLMClient())
    models = []

    def analyse(self, raw, *, resume, progress, presentation_budget):
        settings = self.gateway.settings
        assert resume is None and settings.sponsored and settings.discovery_workers == 1
        assert presentation_budget == fixed_presentation_budget()
        assert ledger_for(settings).document == hashlib.sha256(raw).hexdigest()
        for stage, operation in [("discovery", "DocumentRoute"), ("semantic", "SemanticResolution"),
                                 ("report", "ReportPlan")]:
            model = settings.operation_model(stage, operation)
            models.append(model)
            self.gateway.usage.append(dict(resolved_model=model, cached_input_tokens=0))
        return PipelineResult(document=ParsedDocument(document_id="test", sha256=settings.billing_document,
            safe_filename="test.pdf", page_count=1), profile=DocumentProfile())

    monkeypatch.setattr(DocumentOrchestrator, "analyse_pdf", analyse)
    monkeypatch.setattr(live, "is_complete", lambda result: False)
    outcome = live.run(args)
    assert models == [LUNA, TERRA, SOL]
    assert outcome["sponsored"] and outcome["resolved_model_calls"] == dict.fromkeys(models, 1)
    assert outcome["committed_before_usd"] == outcome["committed_after_usd"] == 0
    assert (args.output / "document_budget.json").is_file()
    assert not any("test-only" in file.read_text("utf-8") for file in args.output.iterdir())


def test_cli_separates_current_estimates_from_missing_receipts_and_local_cache():
    rows = [dict(resolved_model="first", cost_currency="USD", estimated_cost=0.101),
            dict(model="first", cost_currency="USD", estimated_cost=0.202, status="truncated"),
            dict(model="second", cost_currency="USD", estimated_cost=0.033),
            dict(model="first", cost_currency="USD", estimated_cost=10, cache_hit=True),
            dict(model="second", cost_currency="USD", estimated_cost=None)]
    assert live.receipt_estimate(rows) == dict(run_estimated_usd=0.336, run_priced_calls=3, run_unpriced_calls=1,
                                             run_estimated_usd_by_model={"first": 0.303, "second": 0.033})


def test_staged_calls_require_a_preview_and_never_allow_an_extra_edit():
    steps = []
    for operation in ('DecisionAgenda', 'DecisionDraft', 'SemanticReview'):
        preview = {} if operation == 'SemanticReview' else None
        with pytest.raises(ValueError, match='Staged execution'):
            live.check_staged_request(operation, steps, preview, True)
        with pytest.raises(ValueError, match='Staged execution'):
            live.check_staged_request('FittedCopy', steps, preview, False)
        if preview is not None:
            with pytest.raises(ValueError, match='Staged execution'):
                live.check_staged_request(operation, steps, None, False)
        live.check_staged_request(operation, steps, preview, False)
        steps.append(operation)
        with pytest.raises(ValueError, match='Staged execution'):
            live.check_staged_request(operation, steps, preview, False)


@pytest.mark.parametrize('change', [dict(skip_probe=False), dict(decision_only=False),
                                    dict(decision_resume='draft'), dict(decision_agenda='agenda'),
                                    dict(export_pptx=False)])
def test_staged_mode_rejects_incompatible_inputs_before_opening_any_client(change):
    options = dict(decision_staged=True, decision_only=True, skip_probe=True, export_pptx=True)
    with pytest.raises(ValueError, match='--decision-staged'):
        live.run(SimpleNamespace(**{**options, **change}))


def test_process_provider_switch_cannot_relabel_file_key_or_destination(tmp_path, monkeypatch):
    config = tmp_path / '.env'
    for name in ('LLM_API_KEY', 'LLM_BASE_URL', 'OPENAI_API_KEY', 'OPENAI_BASE_URL'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv('LLM_PROVIDER', 'openai')
    foreign = 'LLM_PROVIDER=deepseek\nLLM_BASE_URL=https://api.deepseek.com\nLLM_API_KEY=foreign\n'
    config.write_text(foreign, encoding='utf8')
    with pytest.raises(ValueError, match='No credential'):
        live.settings_for(config, 'openai', 'gpt-6-luna')
    config.write_text(foreign + 'OPENAI_API_KEY=direct-only\n', encoding='utf8')
    settings = live.settings_for(config, 'openai', 'gpt-6-luna')
    assert settings.base_url is None and settings.api_key.get_secret_value() == 'direct-only'


@pytest.mark.parametrize('name', ['LLM_BASE_URL', 'OPENAI_BASE_URL'])
@pytest.mark.parametrize('url', ['https://api.deepseek.com', 'https://api.openai.com.invalid/v1',
                                 'https://api.openai.com/v1/other', 'http://api.openai.com/v1'])
def test_openai_live_rejects_other_destinations_before_client_creation(tmp_path, monkeypatch, name, url):
    monkeypatch.setenv('LLM_PROVIDER', 'openai')
    monkeypatch.setenv('OPENAI_API_KEY', 'direct-only')
    monkeypatch.delenv('OPENAI_BASE_URL', raising=False)
    monkeypatch.setenv(name, url)
    with pytest.raises(ValueError, match='direct OpenAI endpoint'):
        live.settings_for(tmp_path / 'unused', 'openai', 'gpt-6-luna')


def test_strict_cold_requires_fresh_and_forbids_checkpoint():
    for fresh, checkpoint in [(True, Path('forbidden')), (False, None)]:
        with pytest.raises(ValueError, match='--fresh'):
            live.run(SimpleNamespace(strict_cold=True, fresh=fresh, checkpoint=checkpoint, provider='openai'))


def test_transport_diagnostics_exclude_provider_exception_and_raw_body(tmp_path, monkeypatch):
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.services.llm.exceptions import LLMTransportError

    pdf = tmp_path / 'source.pdf'
    pdf.write_bytes(b'%PDF synthetic')
    args = SimpleNamespace(fresh=True, checkpoint=None, pdf=pdf, env=tmp_path/'unused',
        provider='openai', model='gpt-6-luna', output=tmp_path/'run', analysis_timeout_seconds=900,
        skip_probe=True, export_pptx=False)
    client = MockLLMClient()
    secret = 'dummy-transport-secret'

    def reject(*args, **kwargs):
        provider_error = RuntimeError(secret)
        provider_error.response = SimpleNamespace(text=secret)
        raise LLMTransportError('Transport unavailable', attempts=[
            dict(status='failed', http_status=401, detail=secret)]) from provider_error

    def analyse(self, *args, **kwargs):
        return self.gateway.generate_structured([], DocumentProfile, stage='discovery')

    monkeypatch.setattr(live, 'settings_for', lambda *a: LLMSettings(provider='openai', model=args.model))
    monkeypatch.setattr(live, 'create_llm_client', lambda *a: client)
    monkeypatch.setattr(client, 'generate_structured', reject)
    monkeypatch.setattr(DocumentOrchestrator, 'analyse_pdf', analyse)
    assert live.run(args)['failed_http_status'] == 401
    diagnostic, = args.output.glob('structured-error-*.json')
    assert '401' in diagnostic.read_text(encoding='utf8')
    assert all(secret not in f.read_text(encoding='utf8') for f in args.output.glob('*.json'))


def test_cold_rejected_request_stops_without_retry_or_cache_suggestion(tmp_path, monkeypatch):
    from adaptive_document_agent.services.llm.exceptions import LLMTransportError
    pdf = tmp_path / 'source.pdf'
    pdf.write_bytes(b'%PDF synthetic')
    args = SimpleNamespace(strict_cold=True, fresh=True, checkpoint=None, pdf=pdf, env=Path('unused'),
        provider='openai', model='gpt-6-luna', output=tmp_path/'run', analysis_timeout_seconds=900,
        skip_probe=False, export_pptx=False)
    settings = LLMSettings(provider=ProviderName.OPENAI, model=args.model, api_key='test-only')
    monkeypatch.setattr(live, 'settings_for', lambda *a: settings)
    client = MockLLMClient()
    calls = []

    def reject(*args, **kwargs):
        calls.append(1)
        raise LLMTransportError('Request rejected', attempts=[dict(http_status=400, status='failed')])

    monkeypatch.setattr(client, 'generate_text', reject)
    monkeypatch.setattr(live, 'create_llm_client', lambda *a, **kw: client)
    outcome = live.run(args)
    assert calls == [1] and outcome['status'] == 'failed' and not outcome['complete']
    assert outcome['failed_http_status'] == 400 and outcome['failed_stage'] == 'diagnostic'
    assert outcome['failed_operation'] == 'text' and outcome['missing_cache_metrics'] == 1
    assert 'HTTP 400' in outcome['error'] and 'cached work' not in outcome['error']


@pytest.mark.parametrize('cached,retry', [(None, False), (1024, False), (0, False), (0, True)])
def test_strict_cold_isolates_each_request_and_checks_reported_usage(tmp_path, monkeypatch, cached, retry):
    monkeypatch.delenv('ANALYSIS_TIMEOUT_SECONDS', raising=False)
    import sys
    from contextlib import nullcontext
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
    pdf = tmp_path / 'source.pdf'
    pdf.write_bytes(b'%PDF synthetic')
    args = SimpleNamespace(strict_cold=True, fresh=True, checkpoint=None, pdf=pdf, env=Path('unused'),
        provider='openai', model='gpt-6-luna', output=tmp_path/'run', analysis_timeout_seconds=None,
        skip_probe=False, export_pptx=False)
    settings = LLMSettings(provider=ProviderName.OPENAI, model=args.model, api_key='test-only')
    monkeypatch.setattr(live, 'settings_for', lambda *a: settings)
    requests = []
    if retry:
        args.request_timeout_seconds = 240

    class Timeout(Exception):
        status_code = 408

    def completion(**kwargs):
        requests.append(kwargs)
        if retry and len(requests) == 1:
            raise Timeout('Simulated network timeout')
        return SimpleNamespace(model=args.model, usage=dict(prompt_tokens=2048, completion_tokens=1,
            prompt_tokens_details=dict(cached_tokens=cached)),
            choices=[SimpleNamespace(message=SimpleNamespace(content='OK'), finish_reason='stop')])

    monkeypatch.setitem(sys.modules, 'litellm', SimpleNamespace(completion=completion))
    monkeypatch.setattr(LiteLLMProvider, '_request_client', lambda self: nullcontext({}))

    def analyse(self, raw, *, resume, progress):
        assert resume is None and not self.gateway.cache_enabled and raw == pdf.read_bytes()
        self.gateway.generate_text([dict(role='user', content='Reply OK only.')], stage='diagnostic', max_tokens=64)
        return PipelineResult(document=ParsedDocument(document_id='test', sha256='hash',
            safe_filename='test.pdf', page_count=1), profile=DocumentProfile())

    monkeypatch.setattr(DocumentOrchestrator, 'analyse_pdf', analyse)
    monkeypatch.setattr(live, 'is_complete', lambda result: True)
    outcome = live.run(args)
    assert outcome['limit_seconds'] == 1800
    assert outcome['complete'] is (cached == 0)
    assert outcome['provider_cached_input_tokens'] == (cached or 0)
    assert outcome['missing_cache_metrics'] == int(cached is None)
    assert len(requests) == (2 if cached == 0 else 1) + int(retry)
    assert outcome['request_timeout_seconds'] == (240 if retry else settings.timeout_seconds)
    assert all(r['timeout'] == outcome['request_timeout_seconds'] for r in requests)
    assert len({r['extra_body']['prompt_cache_key'] for r in requests}) == len(requests)
    assert all(r['messages'] == requests[0]['messages'] for r in requests)
    live.LLMGateway(live.create_llm_client(settings), settings, cache_enabled=False).generate_text(
        [dict(role='user', content='Reply OK only.')], stage='diagnostic', max_tokens=64)
    assert 'prompt_cache_key' not in requests[-1].get('extra_body', {})


def test_live_driver_reads_openai_fast_mode_from_its_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_FAST_MODE", raising=False)
    config = tmp_path / ".env"
    config.write_text("OPENAI_API_KEY=test-only\nOPENAI_FAST_MODE=true\n", encoding="utf-8")
    assert live.settings_for(config, "openai", "gpt-6-luna").openai_fast_mode
    monkeypatch.setenv("OPENAI_FAST_MODE", "false")
    assert not live.settings_for(config, "openai", "gpt-6-luna").openai_fast_mode


@pytest.mark.parametrize('speed', [None, False, True])
def test_fresh_entry_reads_only_original_pdf_and_uses_one_clock(tmp_path,monkeypatch,speed):
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    pdf=tmp_path/'original.pdf';pdf.write_bytes(b'%PDF synthetic test only')
    args=SimpleNamespace(fresh=True,checkpoint=tmp_path/'MUST-NOT-BE-READ.json',pdf=pdf,
        env=Path('unused'),provider='openai',model='gpt-6-luna',output=tmp_path/'run',
        analysis_timeout_seconds=2700,skip_probe=True,export_pptx=False,openai_fast_mode=speed)
    monkeypatch.setattr(live,'settings_for',lambda *a:LLMSettings(provider=ProviderName.MOCK,model='mock',openai_fast_mode=True))
    monkeypatch.setattr(live,'create_llm_client',lambda *a:MockLLMClient())
    calls=[]
    def analyse(self,raw,*,resume,progress):
        assert raw==pdf.read_bytes() and resume is None and not self.gateway.cache_enabled
        assert self.gateway.settings.openai_fast_mode == (True if speed is None else speed)
        calls.append(self.gateway.run_deadline)
        return PipelineResult(document=ParsedDocument(document_id='test',sha256=hashlib.sha256(raw).hexdigest(),
            safe_filename='test.pdf',page_count=1),profile=DocumentProfile())
    monkeypatch.setattr(DocumentOrchestrator,'analyse_pdf',analyse)
    monkeypatch.setattr(live,'is_complete',lambda r:False)
    outcome=live.run(args)
    assert len(calls)==1 and calls[0].limit_seconds==2700
    assert outcome['mode']=='live_fresh_pdf' and outcome['checkpoint'] is None
    assert outcome['resume_supplied'] is False and outcome['request_cache_enabled'] is False


@pytest.mark.parametrize('export_finished_at,complete',[(899,True),(901,False)])
def test_fresh_export_cannot_be_reported_complete_after_fifteen_minute_budget(tmp_path,monkeypatch,
                                                                          export_finished_at,complete):
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.services.analysis_deadline import AnalysisDeadline
    clock=SimpleNamespace(now=0.)
    deadline=AnalysisDeadline(clock=lambda:clock.now,started_at=0,limit_seconds=900)
    monkeypatch.setattr(live,'AnalysisDeadline',lambda **kw:deadline)
    pdf=tmp_path/'original.pdf';pdf.write_bytes(b'%PDF synthetic test only')
    args=SimpleNamespace(fresh=True,checkpoint=None,pdf=pdf,env=Path('unused'),provider='openai',
        model='gpt-6-luna',output=tmp_path/'run',analysis_timeout_seconds=900,
        skip_probe=True,export_pptx=True)
    monkeypatch.setattr(live,'settings_for',lambda *a:LLMSettings(provider=ProviderName.MOCK,model='mock'))
    monkeypatch.setattr(live,'create_llm_client',lambda *a:MockLLMClient())
    monkeypatch.setattr(DocumentOrchestrator,'analyse_pdf',lambda *a,**kw:PipelineResult(
        document=ParsedDocument(document_id='test',sha256='hash',safe_filename='test.pdf',page_count=1),
        profile=DocumentProfile()))
    monkeypatch.setattr(live,'is_complete',lambda r:True)
    def export(*a):
        clock.now=export_finished_at
        return dict(visual_status='passed',slide_count=1)
    monkeypatch.setattr(live,'export_verified',export)
    outcome=live.run(args)
    assert outcome['complete'] is complete and outcome['limit_includes_pptx_qa']
    if not complete:
        assert outcome['failed_stage']=='pptx_export' and outcome['error_type']=='AnalysisTimeLimitExceeded'
