"""A code update must not return a previously completed, incorrectly typed result."""

from types import SimpleNamespace

from adaptive_document_agent.models import DocumentProfile, ParsedDocument, PipelineResult
from adaptive_document_agent.services.llm.config import LLMSettings
from adaptive_document_agent.ui import app
from adaptive_document_agent.utils.caching import DiskCache
from tests.test_streamlit_auto_flow import _Streamlit


def test_new_table_cache_keeps_only_matching_open_reporting_retry():
    from adaptive_document_agent.utils.hashing import sha256_bytes
    raw, settings = b'original-pdf', LLMSettings(model='test')
    old = app._analysis_scope_key(raw, 'focus', settings, extraction_version='extraction-v24')
    new = app._analysis_scope_key(raw, 'focus', settings)
    assert new != old
    checkpoint = PipelineResult(document=ParsedDocument(document_id='doc', sha256=sha256_bytes(raw),
        safe_filename='source.pdf', page_count=1), profile=DocumentProfile(),
        pipeline_version=app.PIPELINE_VERSION, pipeline_state='partial', retry_from='reporting')
    st = SimpleNamespace(session_state=dict(analysis_partial_key=old, analysis_partial=checkpoint,
        analysis_result_key=old, analysis_result=checkpoint, analysis_failure={'scope_key': old, 'scope': None}))
    other = app._analysis_scope_key(raw, 'different', settings)
    app._restore_reporting_retry(st, raw, 'different', settings, other)
    assert app._retry_checkpoint(st, other) is None and st.session_state['analysis_partial_key'] == old
    st.session_state['analysis_attempts'] = {old: {'state': 'running'}}
    assert app._restore_reporting_retry(st, raw, 'focus', settings, new) == old
    st.session_state['analysis_attempts'].clear()
    app._restore_reporting_retry(st, raw, 'focus', settings, new)
    assert app._retry_checkpoint(st, new) is checkpoint and app._analysis_failure(st, new)['scope_key'] == new
    assert st.session_state['analysis_result_key'] == new


def test_simple_reasoning_policy_invalidates_completed_result_cache():
    settings = LLMSettings(model="test", simple_task_reasoning="reduced")
    reduced = app._analysis_scope_key(b"pdf", "", settings)
    settings.simple_task_reasoning = "provider_default"
    assert app._analysis_scope_key(b"pdf", "", settings) != reduced


def test_presentation_revision_changes_finished_result_and_native_export_cache_keys(monkeypatch):
    from adaptive_document_agent.services.export import _build_cache_key
    from adaptive_document_agent.utils import pipeline_version
    result = PipelineResult(document=ParsedDocument(document_id="example", sha256="hash",
                safe_filename="example.pdf", page_count=1), profile=DocumentProfile())
    settings = LLMSettings(model="test")
    scope = app._analysis_scope_key(b"pdf", "", settings)
    native = _build_cache_key(result, "template")
    monkeypatch.setattr(app, "PRESENTATION_VERSION", "changed-layout")
    monkeypatch.setattr(pipeline_version, "PRESENTATION_VERSION", "changed-layout")
    assert scope != app._analysis_scope_key(b"pdf", "", settings)
    assert native != _build_cache_key(result, "template")


def test_new_output_contract_rebuilds_result_without_clearing_other_caches(tmp_path, monkeypatch):
    settings = LLMSettings(model="test")
    cache = DiskCache(tmp_path)
    old_key = app._analysis_scope_key(b"pdf", "", settings)
    old_result = PipelineResult(document=ParsedDocument(document_id="test", sha256="hash",
                               safe_filename="input.pdf", page_count=1), profile=DocumentProfile())
    cache.set_model(f"analysis-result-{old_key}", old_result)
    old_stage_versions = app.ANALYSIS_VERSION, app.EXTRACTION_VERSION
    monkeypatch.setattr(app, "PIPELINE_VERSION", "updated-unit-and-label-contract")
    new_key = app._analysis_scope_key(b"pdf", "", settings)
    assert new_key != old_key
    assert (app.ANALYSIS_VERSION, app.EXTRACTION_VERSION) == old_stage_versions
    current = old_result.model_copy(update={"pipeline_version": app.PIPELINE_VERSION})
    calls = []
    monkeypatch.setattr(app, "create_llm_client", lambda settings: object())
    monkeypatch.setattr(app, "LLMGateway", lambda *args, **kwargs: SimpleNamespace(usage=[]))
    monkeypatch.setattr(app, '_start_analysis_worker', lambda target: target())

    def rebuild(*args, **kwargs):
        calls.append(True)
        return current

    monkeypatch.setattr(app, "DocumentOrchestrator", lambda *args, **kwargs: SimpleNamespace(analyse_pdf=rebuild))
    st = _Streamlit()
    options = dict(scope_key=new_key, analysis_focus="", settings=settings, cache=cache)
    assert app._analyse_upload(st, b"pdf", **options) is current
    assert app._analyse_upload(st, b"pdf", **options) is current
    assert calls == [True]
    assert cache.get_model(f"analysis-result-{old_key}", PipelineResult) == old_result
