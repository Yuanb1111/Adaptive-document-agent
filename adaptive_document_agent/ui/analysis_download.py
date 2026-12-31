"""Re-register JSON downloads without rerunning analysis or presentation export."""
import logging

from adaptive_document_agent.services.export import export_json


def _render(st, result, diagnostics, key, exporter):
    sponsored = getattr(st, "session_state", {}).get("fourier_sponsored") is True
    if not sponsored:
        st.caption('Retained analysis, source evidence and diagnostics; may contain document content.')
    # Clicking refresh reruns only this fragment and registers the file again.
    # It does not click a model retry or rebuild the presentation.
    if sponsored:
        download, refresh = st.columns([3, 1])
        refresh.button("刷新链接", key=key + '_refresh',
                       help="仅在下载链接失效时使用，不重新分析。", use_container_width=True)
    else:
        download = st
        st.button('Refresh JSON download link', key=key + '_refresh',
                  help='Use after sleep or reconnection while this result session is still available. '
                       'Recreates the download from the retained result without model requests.')
    try:
        payload = (exporter(result, pptx_export_diagnostics=diagnostics)
                   if diagnostics is not None else exporter(result))
    except Exception as exc:
        error_type = type(exc).__name__
        logging.getLogger(__name__).warning('JSON export failed (%s)', error_type)
        if sponsored:
            download.button('下载分析数据 (.json)', disabled=True, use_container_width=True)
            st.warning(f'暂时无法下载分析数据（{error_type}），其他格式仍可使用。')
            return
        st.button('Download analysis data (.json)', disabled=True, use_container_width=True)
        st.warning(f'JSON export is unavailable ({error_type}). Other downloads are unaffected.')
        return
    download.download_button('下载分析数据 (.json)' if sponsored else 'Download analysis data (.json)',
                             payload, 'analysis_data.json', 'application/json', key=key,
                             use_container_width=True, on_click='ignore',
                             help="包含原文证据和诊断记录，请谨慎分享。" if sponsored else None)


def render(st, result, *, diagnostics=None, key='analysis_json_download', exporter=None):
    """Result lives in the fragment closure; link refresh performs no pipeline work."""
    st.fragment(_render)(st, result, diagnostics, key, exporter or export_json)


def render_incomplete(st, result, *, scope_key):
    if result.failed_stage:
        details = result.failure_details
        pages = ', '.join(map(str, details.get('source_pages', [])))
        location = f' · source pages {pages}' if pages else ''
        st.error(f"Failed stage: {result.failed_stage}{location}. {details.get('message', '')}")
    st.warning('This analysis is incomplete. Download the retained data and diagnostics below. '
               'Use Retry analysis (reuse successful cache) to continue; PowerPoint remains blocked.')
    render(st, result, key='analysis_json_' + scope_key)
    incomplete_details(st, result)


def incomplete_details(st, result):
    from adaptive_document_agent.services.topic_review_status import topic_review_gaps, coverage_review_gaps
    gaps = topic_review_gaps(result) + coverage_review_gaps(result)
    if gaps:
        with st.expander(f'Unverified analytical coverage ({len(gaps)} entries)', expanded=False):
            st.text('\n'.join(gap['title'] + ': ' + gap['reason'] for gap in gaps))
    failures = [issue for issue in result.validation_warnings
                if issue.severity == 'error' or issue.code == 'company_introduction_unavailable']
    if failures:
        with st.expander('Analysis failure details', expanded=False):
            for issue in failures:
                pages = sorted({e.page for e in issue.evidence})
                prefix = f"PDF {', '.join(map(str, pages))} · " if pages else ""
                st.text(prefix + issue.message)
