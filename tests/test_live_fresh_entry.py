"""Fresh live-driver entry never loads saved analysis or calls resume twice."""
import hashlib
from pathlib import Path
from types import SimpleNamespace
import pytest

from adaptive_document_agent.models import PipelineResult,ParsedDocument,DocumentProfile
from adaptive_document_agent.services.llm import LLMSettings,ProviderName,MockLLMClient
from scripts import run_live_checkpoint as live


def test_strict_cold_requires_fresh_and_forbids_checkpoint():
    for fresh, checkpoint in [(True, Path('forbidden')), (False, None)]:
        with pytest.raises(ValueError, match='--fresh'):
            live.run(SimpleNamespace(strict_cold=True, fresh=fresh, checkpoint=checkpoint, provider='openai'))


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
    import sys
    from contextlib import nullcontext
    from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
    from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
    pdf = tmp_path / 'source.pdf'
    pdf.write_bytes(b'%PDF synthetic')
    args = SimpleNamespace(strict_cold=True, fresh=True, checkpoint=None, pdf=pdf, env=Path('unused'),
        provider='openai', model='gpt-6-luna', output=tmp_path/'run', analysis_timeout_seconds=900,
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
