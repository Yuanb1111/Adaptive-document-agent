"""The public upload page. All controls run through native Streamlit widgets."""
from html import escape

from adaptive_document_agent.services.analysis_deadline import analysis_limit_seconds
from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION
from .branding import ASSETS, GUIDE_URL, _logo_uri
from .completion_notification import render_settings
from .research_progress import PHASE_NAMES, milestone

FILE_KEY = "prospectus_pdf"
_STAGE = {
    "startup": "正在准备分析", "pdf_reading": "正在读取 PDF", "requirements": "正在确认研究要求",
    "discovery": "正在梳理章节与分析范围", "extraction": "正在提取并核对原文数据",
    "analysis_selection": "正在筛选研究问题", "calculation": "正在计算与交叉核验",
    "report_planning": "正在编写研究报告", "chart_generation": "正在生成图表",
    "presentation_planning": "正在组织演示文稿", "executive_briefing": "正在核验研究摘要",
    "report_audit_scope": "正在复核财务口径", "presentation_budget": "正在安排演示页数",
    "final_briefing": "正在复核关键结论", "source_integration": "正在核实引用",
    "requirements_review": "正在检查研究要求", "finalization": "正在准备导出",
    "localization": "正在校对演示文稿", "export_evidence": "正在复核 PPT 证据",
    "export_build": "正在生成 PPT", "export_layout": "正在检查 PPT 版面",
    "introduction": "正在撰写概览", "introduction_reading": "正在核对概览原文",
    "introduction_content_repair": "正在修订概览", "introduction_review": "正在复核概览",
}


def progress_html(progress):
    step = milestone(progress.label)
    title = step.title if step else _STAGE.get(progress.stage_id, "正在分析文档")
    if progress.state == "complete":
        title = "分析完成，PPT 可下载"
    elif progress.state == "error":
        title = progress.failure_hint or ("PPT 未通过导出检查" if "PowerPoint" in progress.label else "分析未完成")
        if phase := PHASE_NAMES.get(progress.stage_id):
            title = f"在「{phase}」阶段停止。{title}"
    pct = int(progress.percent)
    return (f'<div class="fourier-meter is-{progress.state}">'
            f'<div role="status"><strong>{escape(title)}</strong><b>{pct}%</b></div>'
            f'<div role="progressbar" aria-label="分析与导出进度" aria-valuemin="0" aria-valuemax="100" '
            f'aria-valuenow="{pct}">'
            f'<i style="width:{pct}%"></i></div></div>')


def enabled(st):
    return getattr(st, "session_state", {}).get("fourier_sponsored") is True


def receipts(st, scope_key, rows=()):
    """Include a completed page selection until the worker takes its receipts."""
    pending = st.session_state.get("analysis_scope_usage_pending", {})
    if pending.get("key") == scope_key:
        return [*rows, *pending.get("records", [])]
    return list(rows)


def upload(st, readiness):
    """Read options before dispatch, with the file input first in the visual order."""
    css = (ASSETS / "sponsored.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    st.markdown(
        '<div class="fourier-nav">'
        f'<img src="{_logo_uri()}" alt="FOURIER 傅利叶">'
        '<span class="fourier-product">IPO Insight</span>'
        f'<a href="{GUIDE_URL}" target="_blank" rel="noopener noreferrer" '
        'aria-label="零基础上手手册 PDF，在新窗口打开">零基础上手手册'
        '<svg aria-hidden="true" width="15" height="15" viewBox="0 0 16 16" fill="none">'
        '<path d="M4 12 12 4 M4 4h8v8" stroke="currentColor" stroke-width="1.6"/></svg></a></div>',
        unsafe_allow_html=True)
    with st.container(key="fourier_upload"):
        slot = st.container()
        with st.expander("分析设置", icon=":material/tune:", expanded=False):
            source_only = st.radio(
                "输出方式", ["研究报告与 PPT", "仅生成原文幻灯片"], horizontal=True,
                help="仅生成原文幻灯片时，PDF 仍会上传至本站，但不会发送给模型。") == "仅生成原文幻灯片"
            structure = st.radio("报告结构", ["16 页投资研究（中文）", "自动选题"], horizontal=True,
                                 disabled=source_only, help="投资研究按业务问题定位原文，自动选题按文件内容安排结构。")
            focus = st.text_area("研究重点与输出要求", height=88, max_chars=6000, disabled=source_only,
                                 placeholder="例如，用中文分析收入质量、现金流和主要风险。",
                                 help="请在上传前设置。上传后修改研究要求会启动新的分析。")
            review = st.toggle("先确认分析页码", value=False, disabled=source_only,
                               help="开启后需手动确认页码，默认上传后立即分析。")
            guided = structure == "16 页投资研究（中文）" and not source_only
            if guided:
                st.caption("Luna 定位原文和检查遗漏，Terra 核对财务口径，Sol 复核投资判断和反证。")
            else:
                st.caption("Luna 提取原文，Terra 核对指标和争议，Sol 规划报告并复核关键结论。")
            st.caption(f"每份 PDF 由站点承担最多 US$5，含重试和修改。分析限时 {analysis_limit_seconds() / 60:g} 分钟，"
                       "超时后保留已有结果，已发送的请求仍可能计费。PPT 最多 20 页。")
            render_settings(st)
            backend = readiness["backend"] if readiness["ready"] else "暂不可用"
            st.caption(f"PowerPoint · {backend}　｜　版本 {PIPELINE_VERSION}")
        with slot:
            if source_only:
                title, subtitle = "原文幻灯片", "选取 PDF 原文页面生成阅读副本，不进行模型分析。"
            elif review:
                title, subtitle = "招股书分析", "上传 PDF，确认分析页码后生成研究报告和可编辑的 PPT。"
            else:
                title, subtitle = "招股书分析", "上传一份 PDF，自动生成研究报告和可编辑的 PPT。关键结论附原文页码。"
            st.markdown(
                f'<div class="fourier-intro"><h1>{title}</h1><p>{subtitle}</p></div>',
                unsafe_allow_html=True)
            if not source_only:
                st.info("文档内容将发送至 OpenAI，请只上传可分享的文件。")
            uploaded = st.file_uploader("上传一份 PDF", type=["pdf"], key=FILE_KEY,
                                        label_visibility="collapsed", accept_multiple_files=False)
    return uploaded, focus, review, source_only, "investment-review" if guided else None


def failure_message(result, message):
    """Keep diagnostics out of the headline. Never claim a blocked deck is ready."""
    stage = getattr(result, 'failed_stage', '')
    if stage == 'document_budget':
        return "剩余额度不足，已停止模型调用。可下载现有数据。"
    if stage == 'analysis_time_limit':
        return "本轮分析已超时，已保留现有数据。"
    if stage == 'executive_brief':
        return "研究摘要未通过核验，已保留原文和分析数据。"
    if stage == 'research_review':
        return "研究稿未通过全部审阅，已保留原文、草稿和审阅记录。"
    if stage == 'document_discovery':
        details = getattr(result, "failure_details", None) or {}
        if str(details.get("message", "")).startswith("No readable source passages."):
            return "所选页没有可读取的文字，请使用含文字层的 PDF 或先完成 OCR。"
        return "未能完成原文定位，请查看诊断信息和模型用量。"
    if stage == 'extraction':
        details = result.failure_details or {}
        pages = details.get("source_pages") or details.get("pages") or []
        detail = "（PDF 第 " + "、".join(str(p) for p in pages[:5]) + (" 等" if len(pages) > 5 else "") + " 页）" if pages else ""
        if details.get("codes") == ["conflicting_values"] and details.get("error_count"):
            return (f"有 {details['error_count']} 组数值冲突{detail}，已停止分析。"
                    "可下载分析数据核对原表。")
        return f"原文数据未通过核验{detail}，已保留提取结果。"
    if result:
        return "分析尚未通过全部检查，可下载已保留的数据。"
    if "interrupted" in message.lower():
        return "本次分析中断，可以重试。"
    return "本次分析未完成，请检查文件或查看诊断信息。"


def details(st, failure):
    st.text(failure["message"])
    if failure.get("diagnostics"):
        import json
        st.download_button("下载故障诊断 (.json)", json.dumps(failure["diagnostics"], ensure_ascii=False, indent=2),
                           "analysis_failure_diagnostics.json", "application/json",
                           key="download_analysis_failure_diagnostics", on_click="ignore")


def result_title(st, result, filename):
    st.markdown(
        '<div class="fourier-output"><h2>研究成果</h2>'
        f'<span>{escape(filename)} · {int(result.document.page_count):,} 页</span></div>',
        unsafe_allow_html=True)
    from adaptive_document_agent.agent.guided.comparison import EXCLUDED
    withheld = [w for w in getattr(result, "validation_warnings", ()) if w.code == EXCLUDED]
    if withheld:
        st.caption(f"有 {len(withheld)} 组数值未能确认可比口径，相关行已排除在图表之外。"
                   "分析数据中保留了原值、页码和原因。")


def downloads(st, result, pptx_bytes, *, legacy, degraded, qa, raw_pdf):
    """Show the two main outputs first, including an independent report on PPT failure."""
    from .exports import render_report_downloads
    deck, report = st.columns(2)
    if pptx_bytes:
        label = ("下载旧版草稿 (.pptx)" if legacy else "下载原文证据草稿 (.pptx)" if degraded
                 else "下载演示文稿 (.pptx)")
        deck.download_button(label, pptx_bytes, "analysis_presentation.pptx",
                             "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                             type="primary", use_container_width=True, on_click="ignore")
    else:
        deck.button("演示文稿暂不可用", disabled=True, use_container_width=True)
    with st.expander("分析数据与其他格式", expanded=False):
        markdown, csv = st.columns(2)
        data = st.container()
    render_report_downloads(st, result, (markdown, report, csv, data),
                            pdf_cache=st.session_state.setdefault("pdf_export_cache", {}),
                            pptx_export_diagnostics=qa)
    if qa is not None:
        import json
        with st.expander("查看 PPT 导出问题", expanded=False):
            for issue in qa["critical_errors"]:
                st.text(issue["message"])
            st.download_button("下载导出诊断 (.json)", json.dumps(qa, indent=2),
                               "qa_report.json", "application/json", on_click="ignore")
            if raw_pdf and raw_pdf.startswith(b"%PDF-") and st.toggle("生成原文幻灯片，不调用模型", value=False):
                from .source_reading import render_source_copy
                render_source_copy(st, raw_pdf, result.document.safe_filename)


def diagnostics(st, failure, raw_pdf, filename, result=None):
    with st.expander("诊断信息与原文副本", expanded=False):
        if failure:
            details(st, failure)
        if result is not None:
            from .analysis_download import incomplete_details
            incomplete_details(st, result)
        if raw_pdf.startswith(b"%PDF-") and st.toggle("生成原文幻灯片，不调用模型", value=False):
            from .source_reading import render_source_copy
            render_source_copy(st, raw_pdf, filename)


def incomplete(st, result, scope_key, raw_pdf, filename, failure):
    """One status and one usage table. Leave the original diagnostic available."""
    from .analysis_download import render
    if not failure:
        from .llm_costs import render as render_costs
        st.error(failure_message(result, ""))
        render_costs(st, result.llm_usage)
    render(st, result, key="analysis_json_" + scope_key)
    diagnostics(st, failure, raw_pdf, filename, result)
