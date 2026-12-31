"""Professional Streamlit shell over the stable orchestration API."""

import logging
from threading import Lock

from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.services.analysis_deadline import analysis_limit_label
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.utils.hashing import sha256_bytes
from adaptive_document_agent.utils.pipeline_version import (
    PIPELINE_VERSION, ANALYSIS_VERSION, EXTRACTION_VERSION, PRESENTATION_VERSION,
)

from . import analysis, branding, data, deliverables, overview, quality, sources, technical
from .deployment import cache_for_session, is_public_deployment
from .sidebar import render_sidebar
from .analysis_job import execute as execute_analysis, new_attempt, snapshot as attempt_snapshot
from .analysis_job import start_worker as _start_analysis_worker
from adaptive_document_agent.services.pipeline_completion import is_complete

_LOGGER = logging.getLogger("adaptive_document_agent.timing.analysis_attempt")
_ATTEMPT_LOCK = Lock()


def _analysis_scope_key(raw_pdf: bytes, analysis_focus: str, settings, *, extraction_version=None) -> str:
    """Invalidate finished outputs independently of reusable model/extraction caches."""
    return sha256_bytes(
        "|".join(
            (
                PIPELINE_VERSION,
                PRESENTATION_VERSION,
                ANALYSIS_VERSION,
                extraction_version or EXTRACTION_VERSION,
                sha256_bytes(raw_pdf),
                analysis_focus.strip(),
                settings.provider.value,
                settings.model,
                settings.base_url or "",
                settings.privacy_mode.value,
                str(sorted(settings.stage_models.items())),
                str(settings.temperature),
                str(settings.discovery_thinking),
                str(settings.simple_task_reasoning),
                str(settings.discovery_chunk_tokens),
                str(settings.semantic_batch_size),
                str(settings.deepseek_price_band),
                *(('sponsored-v2',) if settings.sponsored else ()),
                # Keep existing default checkpoints addressable on upgrade.
                *(('full_catalog',) if settings.presentation_strategy == 'full_catalog' else ()),
            )
        ).encode("utf-8")
    )


def _analysis_failure(st, scope_key):
    attempt = st.session_state.get("analysis_attempts", {}).get(scope_key)
    if attempt and attempt["state"] in {"failed", "interrupted", "partial"}:
        return attempt["failure"]
    failure = st.session_state.get("analysis_failure")
    return failure if failure and failure["scope_key"] == scope_key else None


def _render_analysis_failure(st, failure, progress=None):
    from .completion_notification import notify_outcome
    attempt = st.session_state.get('analysis_attempts', {}).get(failure['scope_key'], {})
    notify_outcome(st, 'analysis_interrupted' if attempt.get('state') == 'interrupted'
                   else 'analysis_failed', scope_key=failure['scope_key'])
    if progress:
        if 'progress' in attempt:
            progress.restore(attempt_snapshot(attempt)['progress'])
        else:
            progress.fail("Analysis could not be completed")
    from . import sponsored_page
    if sponsored_page.enabled(st):
        result = attempt.get("result") or _retry_checkpoint(st, failure["scope_key"])
        hint = sponsored_page.failure_message(result, failure["message"])
        if progress:
            progress.failure_hint = hint
            progress.render()
        else:
            st.error(hint)
        from .llm_costs import render as render_costs
        records = failure.get("usage") or getattr(result, "llm_usage", [])
        render_costs(st, sponsored_page.receipts(st, failure["scope_key"], records))
        return
    st.error(failure["message"])
    if failure.get('diagnostics'):
        import json
        st.download_button('Download failure diagnostics (.json)',
            json.dumps(failure['diagnostics'], ensure_ascii=False, indent=2),
            'analysis_failure_diagnostics.json', 'application/json',
            key='download_analysis_failure_diagnostics', on_click='ignore',
            help='Includes model responses derived from your document. Share only with intended recipients.')
    if failure["usage"]:
        from .llm_costs import render as render_costs
        render_costs(st, failure["usage"])


def _retry_checkpoint(st, scope_key):
    result = st.session_state.get('analysis_partial') if st.session_state.get('analysis_partial_key') == scope_key else None
    if result is not None and result.pipeline_version == PIPELINE_VERSION and not any(
            p.table_extraction_status == 'failed' for p in result.document.pages):
        return result
    return None


def _restore_reporting_retry(st, raw_pdf, instructions, settings, scope_key):
    """Keep the open reporting retry when only the borderless table cache version changed."""
    state = st.session_state
    old = state.get('analysis_partial_key')
    if (not old or old == scope_key or scope_key in state.get('analysis_attempts', {})
            or old != _analysis_scope_key(raw_pdf, instructions, settings, extraction_version='extraction-v24')):
        return
    checkpoint = _retry_checkpoint(st, old)
    old_attempt = state.get('analysis_attempts', {}).get(old, {})
    if (checkpoint and checkpoint.document.sha256 == sha256_bytes(raw_pdf)
            and (old_attempt.get('state') == 'running' or not old_attempt.get('published', True))):
        return old
    failure = _analysis_failure(st, old)
    if (checkpoint is None or checkpoint.pipeline_state != 'partial' or checkpoint.retry_from != 'reporting'
            or checkpoint.document.sha256 != sha256_bytes(raw_pdf) or not failure):
        return
    state['analysis_partial_key'] = scope_key
    state['analysis_failure'] = {**failure, 'scope_key': scope_key}
    if state.get('analysis_result_key') == old and state.get('analysis_result') is checkpoint:
        state['analysis_result_key'] = scope_key
    if state.get('analysis_scope_key') == old:
        state['analysis_scope_key'] = scope_key


def _retry_analysis_button(st, scope_key, *, report_outline=None):
    from adaptive_document_agent.agent.retained_analysis_review import needs_catalog_retry
    active=st.session_state.get('analysis_attempts',{}).get(scope_key,{})
    checkpoint = _retry_checkpoint(st, scope_key)
    if checkpoint is not None and checkpoint.failed_stage == 'document_budget':
        return False
    full_catalog = report_outline is None and needs_catalog_retry(checkpoint)
    label = 'Retry with full metric catalog (additional model requests)' if full_catalog else 'Retry analysis (reuse successful cache)'
    if st.session_state.get("fourier_sponsored") is True:
        help_text = ("重试会按所选大纲重新分析，新的模型调用计入本份 PDF 的费用上限。" if report_outline is not None
                     else "重用已有结果，新的模型调用计入本份 PDF 的费用上限。")
        return st.button("使用完整指标重试" if full_catalog else "重试分析", type="primary",
                         key=f"retry_analysis_{scope_key}", disabled=active.get("state") == "running",
                         help=help_text)
    return st.button(label, key=f"retry_analysis_{scope_key}",
                     disabled=active.get('state')=='running')


def _poll_active_attempt(st, attempt, progress):
    current = attempt_snapshot(attempt)
    if current['state'] != 'running':
        # Leave the fragment and publish the result/error through the full app.
        st.rerun()
        return
    if progress:
        progress.mount(st)
        progress.restore(current['progress'])


def _render_active_attempt(st, attempt, progress):
    if progress:
        progress.clear()
    st.fragment(run_every=1)(_poll_active_attempt)(st, attempt, progress)


def _publish_attempt(st, attempt, scope_key, cache, progress):
    """Only the UI thread writes session state or the finished-result cache."""
    current = attempt_snapshot(attempt)
    result = current.get('result')
    if not current['published']:
        if result is not None:
            st.session_state.update(analysis_result=result, analysis_result_key=scope_key,
                                    analysis_result_reused=False)
        failure = current.get('failure')
        if failure:
            st.session_state['analysis_failure'] = failure
            st.session_state['failed_llm_usage'] = failure['usage']
            if current['state'] == 'partial':
                st.session_state.update(analysis_partial=result, analysis_partial_key=scope_key)
        else:
            if cache is not None:
                cache.set_model(f'analysis-result-{scope_key}', result)
            st.session_state.pop('analysis_failure', None)
            st.session_state.pop('analysis_partial', None)
            st.session_state.pop('analysis_partial_key', None)
        attempt['published'] = True
    if progress:
        progress.restore(current['progress'])
    if current.get('failure'):
        _render_analysis_failure(st, current['failure'], progress)
    return result


def _analyse_upload(st, raw_pdf, *, scope_key, analysis_focus, settings, cache, scope=None, force=False, retry=False,
                    progress=None, presentation_budget=None, report_outline=None):
    """Start one worker per attempt, observing it safely across widget reruns."""
    with _ATTEMPT_LOCK:
        attempts = st.session_state.setdefault("analysis_attempts", {})
        previous = attempts.get(scope_key)
        active = previous if previous and previous["state"] == "running" else None
    if active:
        _render_active_attempt(st, active, progress)
        return None
    if previous and not previous.get('published', True):
        result = _publish_attempt(st, previous, scope_key, cache, progress)
        if not (force or retry):
            return result
    failure = _analysis_failure(st, scope_key)
    if failure and not (force or retry):
        _render_analysis_failure(st, failure, progress)
        return st.session_state.get('analysis_partial') if st.session_state.get('analysis_partial_key') == scope_key else None
    # An explicit retry starts a new attempt, retaining successful model caches
    # rather than returning an older complete result from before the failure.
    if not (force or retry) and st.session_state.get("analysis_result_key") == scope_key:
        cached = st.session_state.get("analysis_result")
        if cached is not None and is_complete(cached):
            st.session_state["analysis_result_reused"] = True
            if progress:
                progress.update("Complete")
            return cached
    if not (force or retry) and cache is not None:
        from adaptive_document_agent.models import PipelineResult
        cached = cache.get_model(f"analysis-result-{scope_key}", PipelineResult)
        if cached is not None and is_complete(cached):
            st.session_state["analysis_result_reused"] = True
            st.session_state["analysis_result"] = cached
            st.session_state["analysis_result_key"] = scope_key
            if progress:
                progress.update("Complete")
            return cached
    if not settings.model:
        if progress:
            progress.fail("Configure a model before analysis")
        st.error("Configure a model before analysis.")
        return None
    pending_scope = st.session_state.get("analysis_scope_usage_pending")
    scope_usage = (list(pending_scope["records"]) if (scope is not None or settings.sponsored) and pending_scope
                   and pending_scope["key"] == scope_key else [])
    consume_preview = bool(scope_usage)
    if settings.sponsored and (retry or force) and failure:
        # The server ledger looks after admission across sessions. The download
        # may show this session's earlier paid work only, never another visitor's.
        scope_usage = [*failure.get("usage", []), *scope_usage]
    elif settings.sponsored and force and st.session_state.get("analysis_result_key") == scope_key:
        previous_result = st.session_state.get("analysis_result")
        scope_usage = [*getattr(previous_result, "llm_usage", []), *scope_usage]
    resume = _retry_checkpoint(st, scope_key) if retry and not force and report_outline is None else None
    worker_settings = settings.model_copy(deep=True)
    from adaptive_document_agent.agent.retained_analysis_review import needs_catalog_retry
    if needs_catalog_retry(resume):
        worker_settings.presentation_strategy = 'full_catalog'
    # Streamlit may overlap script runners during a rerun. Claim the attempt
    # after cache lookup, before the first UI write that can interrupt it.
    with _ATTEMPT_LOCK:
        previous = attempts.get(scope_key)
        active = previous if previous and previous["state"] == "running" else None
        pending = previous if previous and not previous.get('published', True) else None
        # Another runner can finish or be interrupted during our cache lookup.
        failure = (previous["failure"] if previous and previous["state"] in {"failed", "interrupted"}
                   and not (force or retry) else None)
        completed = (st.session_state.get("analysis_result")
                     if not (force or retry) and st.session_state.get("analysis_result_key") == scope_key
                     else None)
        if completed is not None and not is_complete(completed):
            completed = None
        if active is None and pending is None and failure is None and completed is None:
            attempt = new_attempt()
            attempts[scope_key] = attempt
    if active:
        _render_active_attempt(st, active, progress)
        return None
    if pending:
        return _publish_attempt(st, pending, scope_key, cache, progress)
    if failure:
        _render_analysis_failure(st, failure, progress)
        return None
    if completed is not None:
        st.session_state["analysis_result_reused"] = True
        if progress:
            progress.update("Complete")
        return completed
    # The worker owns a settings snapshot. Later widget edits cannot alter its
    # provider, credentials, privacy policy or per-stage routing mid-analysis.
    def work():
        execute_analysis(
            attempt, gateway_factory=lambda: LLMGateway(create_llm_client(worker_settings), worker_settings,
                                                        cache_enabled=not force),
            orchestrator_factory=DocumentOrchestrator, raw_pdf=raw_pdf, scope_key=scope_key,
            scope=scope, analysis_focus=analysis_focus, cache=cache, resume=resume,
            report_outline=report_outline,
            presentation_budget=presentation_budget, scope_usage=scope_usage)
    try:
        _start_analysis_worker(work)
    except Exception as exc:
        # A thread-start failure must not leave a permanently "running" record.
        with attempt['lock']:
            attempt['failure'] = {'scope_key': scope_key, 'scope': scope,
                                  'message': f'Analysis could not start: {type(exc).__name__}',
                                  'usage': scope_usage}
            attempt['progress'].fail('Analysis could not start')
            attempt['state'] = 'failed'
    if consume_preview:
        st.session_state.pop('analysis_scope_usage_pending', None)
    if attempt_snapshot(attempt)['state'] != 'running':
        return _publish_attempt(st, attempt, scope_key, cache, progress)
    _render_active_attempt(st, attempt, progress)
    return None


def _custom_upload(st):
    with st.container(border=True):
        branding.section_label(st, "01", "Upload your document")
        with st.expander("Analysis options (optional)", expanded=False):
            analysis_focus = st.text_area(
                "Analysis and PPT requirements (optional)",
                placeholder="e.g. Focus on profitability, explain the business in detail, and append every table from a named chapter.",
                height=88,
                max_chars=6000,
                help="Specify analysis priorities, content detail, narrative language, or a chapter whose tables belong in Data Index. The result shows interpreted requirements and completion checks. Original source-table cells, names, units and periods remain literal. Changing requirements or model after upload starts a new analysis.",
            )
            review_scope = st.toggle(
                "Review page scope before analysis (optional)", value=False,
                help="Review and confirm selected page ranges before deep analysis begins.",
            )
        source_only = st.radio("PowerPoint output", ["Analyse document", "Local source slides only"],
                               horizontal=True, help="The local reading copy makes no model requests.") == "Local source slides only"
        uploaded = st.file_uploader("Upload one PDF", type=["pdf"], accept_multiple_files=False)
        if not source_only:
            st.caption("Analysis starts automatically after upload unless page-scope review is enabled.")
        st.caption(f'Each analysis has a {analysis_limit_label()} limit. After that, no new model requests or retries '
                   'start. Completed evidence is retained. In-flight requests may still be billed.')
    st.caption("PowerPoint includes up to 20 slides in total. Related measures appear together when comparable. "
               "Original passages stay in the notes and analysis data.")
    return uploaded, analysis_focus, review_scope, source_only


def run_app() -> None:
    from adaptive_document_agent.utils.timing import configure_timing_logging
    configure_timing_logging()
    try:
        import streamlit as st
    except ImportError as exc:
        raise RuntimeError("Streamlit is not installed. Install requirements.txt.") from exc

    st.set_page_config(page_title="FOURIER | Document Intelligence", page_icon="📄", layout="wide")
    branding.apply_theme(st)
    from .completion_notification import render_settings as render_notification_settings
    public_deployment = is_public_deployment()
    from adaptive_document_agent.services.llm.exceptions import LLMConfigurationError
    try:
        settings = render_sidebar(st, public_deployment=public_deployment)
    except LLMConfigurationError:
        st.error("The shared analysis connection is unavailable. Please contact the site operator.")
        return
    from . import sponsored_page
    st.session_state["fourier_sponsored"] = settings.sponsored is True
    if not settings.sponsored:
        render_notification_settings(st)
        branding.header(st)
    public_deployment = public_deployment or settings.sponsored
    from adaptive_document_agent.services.export_readiness import check_export_readiness
    readiness = check_export_readiness(st.session_state.setdefault("ppt_readiness_cache", {}))
    if not settings.sponsored:
        with st.sidebar, st.expander("Application status", expanded=False):
            st.caption(f"Running pipeline: {PIPELINE_VERSION}")
            if public_deployment:
                if st.get_option("server.fileWatcherType") == "none":
                    st.caption("Source reload: disabled (restart required for code updates)")
                else:
                    st.warning(
                        "Source reload is enabled. For stable production imports, set "
                        "server.fileWatcherType to 'none' and reboot the app."
                    )
            if readiness["ready"]:
                st.caption(f"PowerPoint export environment ready: {readiness['backend']}")
            else:
                st.caption(readiness["message"])
    if not readiness["ready"]:
        st.warning("PowerPoint export is currently unavailable. Analysis and other download formats remain available.")
    cache = cache_for_session(st.session_state, public_deployment=public_deployment)
    report_outline = None
    if settings.sponsored:
        uploaded, analysis_focus, review_scope, source_only, outline_name = sponsored_page.upload(st, readiness)
        if outline_name:
            from adaptive_document_agent.agent.guided import load_outline
            report_outline = load_outline(outline_name)
    else:
        uploaded, analysis_focus, review_scope, source_only = _custom_upload(st)
    from adaptive_document_agent.services.presentation_requirements import budget_request, fixed_presentation_budget
    presentation_budget = fixed_presentation_budget()
    scope_instructions = budget_request(analysis_focus, presentation_budget)
    if report_outline is not None:
        scope_instructions += "\n" + report_outline.model_dump_json()
    if not uploaded:
        return
    raw_pdf = uploaded.getvalue()
    filename = getattr(uploaded,'name','Source.pdf')
    from .source_reading import render_source_copy
    if source_only:
        render_source_copy(st, raw_pdf, filename, select_pages=True)
        return
    if settings.sponsored:
        from adaptive_document_agent.services.llm.sponsored import bind_upload
        settings = bind_upload(settings, raw_pdf)
    scope_key = _analysis_scope_key(raw_pdf, scope_instructions, settings)
    if report_outline is None:
        scope_key = _restore_reporting_retry(st, raw_pdf, scope_instructions, settings, scope_key) or scope_key
    result = st.session_state.get("analysis_result") if st.session_state.get("analysis_result_key") == scope_key else None
    from .processing_progress import ProcessingProgress
    progress = ProcessingProgress(st.empty(), timer=st.empty())
    progress.public_view = settings.sponsored is True
    if result is not None:
        progress.update("Complete")
    failure = _analysis_failure(st, scope_key)
    retry_button_shown = failure is not None
    retry_requested = _retry_analysis_button(st, scope_key, report_outline=report_outline) if retry_button_shown else False
    analysis_attempted = False
    current_attempt = st.session_state.get('analysis_attempts', {}).get(scope_key)
    if current_attempt and (current_attempt['state'] == 'running' or not current_attempt.get('published', True)):
        # Keep observing even when optional page-scope review is toggled while
        # this exact scope is running. A widget rerun must not hide the monitor.
        analysis_attempted = True
        result = _analyse_upload(
            st, raw_pdf, scope_key=scope_key, analysis_focus=analysis_focus,
            settings=settings, cache=cache, progress=progress,
            scope=failure['scope'] if retry_requested and failure else None,
            retry=retry_requested, presentation_budget=presentation_budget, report_outline=report_outline,
        )
    elif retry_requested:
        analysis_attempted = True
        result = _analyse_upload(
            st, raw_pdf, scope_key=scope_key, analysis_focus=analysis_focus,
            settings=settings, cache=cache, scope=failure["scope"], retry=True,
            progress=progress, presentation_budget=presentation_budget, report_outline=report_outline,
        )
    elif review_scope:
        public = settings.sponsored is True
        if st.button("查看分析页码" if public else "Review analysis scope"):
            if not settings.model:
                st.error("Configure a model before analysis.")
                return
            try:
                gateway = LLMGateway(create_llm_client(settings), settings)
                status = st.status("正在选取分析页码…" if public else "Preparing analysis scope…", expanded=not public)

                def update(stage: str) -> None:
                    status.write(stage)
                    progress.update(stage)

                preview = DocumentOrchestrator(gateway, cache=cache).preview_scope(
                    raw_pdf,
                    progress=update,
                    analysis_focus=scope_instructions if report_outline else analysis_focus,
                )
                st.session_state["analysis_scope"] = preview
                st.session_state["analysis_scope_key"] = scope_key
                pending = st.session_state.get("analysis_scope_usage_pending", {})
                previous = pending.get("records", []) if pending.get("key") == scope_key else []
                st.session_state["analysis_scope_usage_pending"] = {
                    "key": scope_key, "records": [*previous, *gateway.usage],
                }
                status.update(label="分析范围已准备好" if public else "Analysis scope ready", state="complete", expanded=False)
            except Exception as exc:
                usage = list(gateway.usage) if "gateway" in locals() else []
                if public:
                    progress.failure_hint = "暂时无法选取分析页码，请检查 PDF 后重试。"
                progress.fail("Analysis scope could not be prepared")
                if public:
                    from .llm_costs import render as render_costs
                    pending = sponsored_page.receipts(st, scope_key)
                    st.session_state["analysis_scope_usage_pending"] = {
                        "key": scope_key, "records": [*pending, *usage],
                    }
                    previous = failure.get("usage", []) if failure else getattr(result, "llm_usage", [])
                    render_costs(st, sponsored_page.receipts(st, scope_key, previous))
                    with st.expander("诊断信息"):
                        st.text(str(exc))
                    return
                st.error(f"Analysis scope could not be prepared: {exc}")
                if usage:
                    st.session_state["failed_llm_usage"] = usage
                    from .llm_costs import render as render_costs
                    render_costs(st, usage)
                return
        preview = st.session_state.get("analysis_scope") if st.session_state.get("analysis_scope_key") == scope_key else None
        if preview:
            st.subheader("确认分析页码" if public else "Confirm analysis scope")
            st.dataframe(
                [
                    {
                        "Section": item.title,
                        "Start page": item.start_page,
                        "End page": item.end_page,
                        "Pages": item.end_page - item.start_page + 1,
                        "Why selected": item.reason,
                    }
                    for item in preview.page_ranges
                ],
                use_container_width=True,
                hide_index=True,
            )
            st.caption(f"本次选取 {preview.selected_page_count} 页，文件共 {preview.page_count} 页。" if public else
                       f"Selected {preview.selected_page_count} of {preview.page_count} pages. Confirm to replace the automatic analysis with these ranges.")
            confirmed = st.checkbox("已确认分析页码" if public else "I confirm these page ranges for deep analysis",
                                    key=f"confirm_{scope_key}")
            if st.button("开始分析所选页面" if public else "Analyse selected pages", type="primary", disabled=not confirmed):
                analysis_attempted = True
                result = _analyse_upload(
                    st, raw_pdf, scope_key=scope_key, analysis_focus=analysis_focus,
                    settings=settings, cache=cache, scope=preview, force=True,
                    progress=progress, presentation_budget=presentation_budget, report_outline=report_outline,
                )
        elif result is None and not failure:
            st.info("请先查看并确认分析页码，或关闭「先确认分析页码」自动开始。" if public else
                    "Review and confirm the page scope before starting deep analysis, or turn off this optional review to run automatically.")
        if public and not analysis_attempted and not failure and result is None:
            pending = sponsored_page.receipts(st, scope_key)
            if pending or preview:
                from .llm_costs import render as render_costs
                render_costs(st, pending)
    else:
        analysis_attempted = True
        result = _analyse_upload(
            st, raw_pdf, scope_key=scope_key, analysis_focus=analysis_focus,
            settings=settings, cache=cache,
            progress=progress, presentation_budget=presentation_budget, report_outline=report_outline,
        )
    if not analysis_attempted and failure:
        _render_analysis_failure(st, failure, progress)
        result = (st.session_state.get('analysis_partial')
                  if st.session_state.get('analysis_partial_key') == scope_key else None)
    if result is None:
        if _analysis_failure(st, scope_key) and not retry_button_shown:
            _retry_analysis_button(st, scope_key, report_outline=report_outline)
        if _analysis_failure(st, scope_key):
            if settings.sponsored:
                sponsored_page.diagnostics(st, _analysis_failure(st, scope_key), raw_pdf, filename)
            else:
                render_source_copy(st, raw_pdf, filename)
        return
    if not settings.sponsored:
        branding.result_heading(st, result)
    if not is_complete(result):
        # Diagnostics are useful even when mandatory editorial work failed.
        # Never route this download through finalization, PPT QA or rendering.
        from .analysis_download import render_incomplete
        if settings.sponsored:
            failure = _analysis_failure(st, scope_key)
            if failure and not retry_button_shown:
                _retry_analysis_button(st, scope_key, report_outline=report_outline)
            sponsored_page.incomplete(st, result, scope_key, raw_pdf, filename, failure)
        else:
            render_incomplete(st, result, scope_key=scope_key)
            render_source_copy(st, raw_pdf, filename)
        return
    if settings.sponsored:
        sponsored_page.result_title(st, result, filename)
        delivery = st.container()
        costs = st.container()
    else:
        delivery = None
    from contextlib import nullcontext
    with st.expander("编辑与导出设置", expanded=False) if settings.sponsored else nullcontext():
        with st.expander("重新分析或导出" if settings.sponsored else "Rerun analysis or rebuild presentation", expanded=False):
            st.caption("重新分析会产生模型费用。仅重新生成 PPT 会复用已有的研究结果。" if settings.sponsored else
                       "Reanalysis makes new model requests. Rebuilding PowerPoint reuses the existing analysis.")
            if st.button("重新分析 PDF（将产生费用）" if settings.sponsored else "Reanalyse PDF (ignore model cache)"):
                result = _analyse_upload(
                    st, raw_pdf, scope_key=scope_key, analysis_focus=analysis_focus,
                    settings=settings, cache=cache, force=True, progress=progress,
                    scope=(st.session_state.get("analysis_scope") if review_scope
                           and st.session_state.get("analysis_scope_key") == scope_key else None),
                    presentation_budget=presentation_budget, report_outline=report_outline,
                )
                if result is None:
                    if not retry_button_shown:
                        _retry_analysis_button(st, scope_key, report_outline=report_outline)
                    return
            if st.button("仅重新生成 PPT" if settings.sponsored else "Regenerate PowerPoint only"):
                st.session_state["ppt_build_cache"] = {}
                st.session_state["ppt_visual_cache"] = {}
                from .completion_notification import begin_export_run
                begin_export_run(st, scope_key)
                st.caption("正在使用已有的研究结果重新生成和检查 PPT。" if settings.sponsored else
                           "Reusing the existing analysis; rebuilding PowerPoint and rerunning export checks.")

        from adaptive_document_agent.utils.timing import record_timing
        from . import result_explorer
        from .finalization import render as render_finalization
        from .llm_costs import render as render_costs
        result = render_finalization(st, result, settings, scope_key)
        if settings.sponsored:
            # Publish receipts before rendering. A failed or interrupted PPT
            # export cannot hide completed model work.
            with costs:
                render_costs(st, sponsored_page.receipts(st, scope_key, result.llm_usage))
        with record_timing({}, "result_downloads"):
            if settings.sponsored:
                deliverables.render(st, result, raw_pdf, progress, delivery=delivery)
            else:
                deliverables.render(st, result, raw_pdf, progress)
    if settings.sponsored:
        with st.expander("查看研究结论与原文证据", expanded=False):
            result_explorer.render(st, result, scope_key)
        return
    render_costs(st, result.llm_usage)
    st.divider()
    branding.section_label(st, "03", "Explore the evidence")
    st.caption("Read the findings, inspect the exact chart data, and trace each conclusion back to its source.")
    result_explorer.render(st, result, scope_key)
    _LOGGER.info("Result interface ready: charts=%d observations=%d", len(result.charts), len(result.observations))
