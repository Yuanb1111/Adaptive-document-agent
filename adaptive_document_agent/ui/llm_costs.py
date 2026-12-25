"""Readable stage totals and a downloadable model-call ledger."""

from adaptive_document_agent.services.llm.costs import summarize_usage
from adaptive_document_agent.services.llm.usage_export import export_usage_csv, usage_rows
from .model_usage import receipt_currency, usage_html


def render(st, records: list[dict]) -> None:
    sponsored = getattr(st, "session_state", {}).get("fourier_sponsored") is True
    if not records and not sponsored:
        return
    records = receipt_currency(records, sponsored=sponsored)
    summary = summarize_usage(records)
    html = usage_html(records, sponsored=sponsored)
    if html:
        st.markdown(html, unsafe_allow_html=True)
    if not records:
        st.caption("本次任务尚无模型调用记录。")
        return
    unknown = sum(row["unknown_cost_calls"] for row in summary["by_currency"])
    unmetered = sum(row["unmetered_attempts"] for row in summary["by_currency"])
    if unknown or unmetered:
        st.caption((f"尚有 {unknown} 次调用费用未知，{unmetered} 次失败请求缺少计量。仅列已知小计。"
                    if sponsored else f"Cost coverage incomplete. {unknown} unpriced calls and {unmetered} unmetered attempts."))
    st.caption("按本次任务的 API 用量估算，含重试，以服务商账单为准。" if sponsored else
               "Estimated from recorded API usage, including retries. Provider billing may differ.")
    with st.expander("查看调用明细" if sponsored else "Model costs by stage and per call", expanded=False):
        st.caption("输出包含推理 Token。应用缓存命中不产生 API 请求。缺失数据用 — 标注，≥ 表示已知下限。"
                   if sponsored else "Output includes reasoning. App cache hits make no provider request. "
                   "A dash indicates unknown usage and ≥ marks a lower bound.")
        st.dataframe(summary["by_stage"], use_container_width=True)
        st.dataframe(usage_rows(records), use_container_width=True)
        st.download_button("下载费用明细 (.csv)" if sponsored else "Download model cost details (.csv)", export_usage_csv(records),
                           "llm_cost_details.csv", "text/csv", key="download_llm_cost_details",
                           on_click="ignore")
