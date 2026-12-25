"""Receipts belong to the visitor's task, even when a gate stops delivery."""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from adaptive_document_agent.services.llm import LLMSettings
from adaptive_document_agent.services.llm.document_budget import LUNA, SOL, TERRA
from adaptive_document_agent.ui.model_usage import usage_breakdown, usage_html
from adaptive_document_agent.ui.sponsored_page import receipts
from tests.test_fourier_ui import sample_result


def test_public_guide_is_served_from_the_app_static_directory():
    from adaptive_document_agent.ui.branding import GUIDE_URL
    assert GUIDE_URL.startswith("app/static/")
    filename = Path(__file__).resolve().parents[1] / GUIDE_URL.removeprefix("app/")
    assert filename.read_bytes().startswith(b"%PDF-")


def paid(model, inputs, outputs, cost, **changes):
    row = dict(model=model, stage="review", input_tokens=inputs, output_tokens=outputs,
               reasoning_tokens=outputs, cost_currency="USD", estimated_cost=cost,
               cost_details=dict(estimated_cost_min=cost, estimated_cost_max=cost))
    return {**row, **changes}


def test_includes_rejected_output_excludes_cache_and_uses_unrounded_subtotals():
    data = [
        paid(LUNA, 500_000, 4000, .019944, status="invalid_format"),
        paid(LUNA, 450_500, 700, .002044, cached_input_tokens=100_000),
        paid(SOL, 150_000, 800, .060044, resolved_model=SOL + "-2026-01-01"),
        paid(TERRA, 123, 123, 7, cache_hit=True),
    ]
    (rows, total), = usage_breakdown(data, sponsored=True)
    assert [r["model"] for r in rows] == [LUNA, TERRA, SOL]
    assert [r["calls"] for r in rows] == [2, 0, 1]
    assert [r["amount"] for r in rows] == ["0.0220", "0.0000", "0.0600"]
    assert total["inputs"] == "1,100,500" and total["outputs"] == "5,500"
    assert total["calls"] == 3 and total["amount"] == "0.0820"
    assert "未调用" in usage_html(data, sponsored=True)
    assert data[1]["cached_input_tokens"] == 100_000


def test_missing_receipts_never_display_as_free_or_duplicate_currency():
    failed = {"model": SOL, "status": "request_failed", "attempts": [{"status": "failed"}]}
    rows = [paid(LUNA, 1200, 25, .00001234), failed]
    (items, total), = usage_breakdown(rows, sponsored=True)
    assert items[0]["amount"] == "0.00001234"
    assert items[-1]["amount"] == items[-1]["inputs"] == items[-1]["outputs"] == "—"
    assert total["inputs"] == "≥ 1,200" and total["outputs"] == "≥ 25"
    assert total["amount"] == "≥ 0.00001234" and not total["complete"]
    assert "已知小计" in usage_html(rows, sponsored=True)
    assert "cost_currency" not in failed
    assert usage_breakdown([failed])[0][1]["currency"] == "unknown"


def test_foreign_currency_ranges_unknown_counters_and_html_in_model_names():
    values = [
        paid("external<script>", 500, None, None, cost_currency="CNY",
             cost_details=dict(estimated_cost_min=.04001, estimated_cost_max=.07003)),
        paid(SOL, 600, 8, .3, attempts=[{"status": "failed"}, {"status": "success"}]),
    ]
    (_, cny), (_, usd) = usage_breakdown(values)
    assert (cny["currency"], cny["amount"], cny["outputs"]) == ("CNY", "0.0400–0.0700", "—")
    assert (usd["currency"], usd["amount"]) == ("USD", "≥ 0.3000")
    html = usage_html(values)
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert html.count("<tfoot>") == 2


def test_no_requests_and_separate_page_review_receipts():
    (rows, total), = usage_breakdown([], sponsored=True)
    assert len(rows) == 3 and total["amount"] == "0.0000" and total["calls"] == 0
    pending = {"key": "a", "records": [paid(TERRA, 413, 7, .004)]}
    st = SimpleNamespace(session_state={"analysis_scope_usage_pending": pending})
    assert receipts(st, "b") == []
    assert receipts(st, "a", [paid(LUNA, 5, 3, .003)])[1] == pending["records"][0]
    assert len(pending["records"]) == 1


@pytest.mark.parametrize("state", ["success", "export_blocked", "partial", "interrupted"])
def test_real_widgets_show_one_receipt_on_success_and_failure(state, monkeypatch, tmp_path):
    import streamlit as st
    from adaptive_document_agent.services import export_readiness, presentation_editorial
    from adaptive_document_agent.services.qa_reporter import CriticalQAError
    from adaptive_document_agent.ui import app, completion_notification, deliverables
    from adaptive_document_agent.utils import timing

    result = sample_result()
    result.llm_usage = [paid(LUNA, 12345, 678, .0452), paid(TERRA, 2345, 246, .022)]
    if state == "partial":
        result.pipeline_state = "partial"
        result.failed_stage = "executive_brief"
        result.failure_details = {"message": "Detail available for diagnosis"}
    monkeypatch.setenv("PUBLIC_DEPLOYMENT", "true")
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setattr(LLMSettings, "from_env", classmethod(lambda cls: cls()))
    monkeypatch.setattr(timing, "configure_timing_logging", lambda: None)
    monkeypatch.setattr(export_readiness, "check_export_readiness", lambda _: {"ready": True, "backend": "test"})
    monkeypatch.setattr(presentation_editorial, "review_presentation", lambda *args: [])
    monkeypatch.setattr(completion_notification, "notify_outcome", lambda *a, **kw: None)
    monkeypatch.setattr(completion_notification, "notify_export_ready", lambda *a, **kw: None)
    monkeypatch.setattr(st, "file_uploader", lambda *a, **kw: BytesIO(b"upload")
                        if kw.get("key") == "prospectus_pdf" else None)

    def receive(st, raw, *, scope_key, **options):
        assert options["settings"].sponsored
        if state in {"partial", "interrupted"}:
            record = dict(scope_key=scope_key, scope=None, message="Stopped", usage=result.llm_usage)
            job = app.new_attempt()
            job.update(state=state, failure=record, result=result if state == "partial" else None)
            job["progress"].fail("Analysis stopped")
            st.session_state["analysis_attempts"] = {scope_key: job}
            return app._publish_attempt(st, job, scope_key, None, options["progress"])
        return result

    def export(*args, **kwargs):
        assert state not in {"partial", "interrupted"}
        if state == "export_blocked":
            raise CriticalQAError("Blocked")
        report = SimpleNamespace(cache_hit=False, status="passed", attempts=1, coverage=[], issues=[], to_dict=lambda: {})
        return SimpleNamespace(payload=b"payload", report=report, timings_ms={"ppt_export_total": 10}, build_cache_hit=False)

    monkeypatch.setattr(app, "_analyse_upload", receive)
    monkeypatch.setattr(deliverables, "export_pptx_with_report", export)
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=45)
    page.secrets["ipo_insight"] = dict(sponsored=True, openai_api_key="test-only")
    page.run()
    assert not page.exception, page.exception
    markup = "\n".join(item.value for item in page.markdown)
    assert markup.count('<div class="fourier-usage">') == 1
    assert "14,690" in markup and "924" in markup and "0.0672" in markup
    assert "Sol" in markup and "未调用" in markup and "分析设置" in [exp.label for exp in page.expander]
    downloads = [b.proto.label for b in page.get("download_button")]
    assert downloads.count("下载费用明细 (.csv)") == 1
    assert ("下载分析数据 (.json)" in downloads) == (state != "interrupted")
    assert ("下载演示文稿 (.pptx)" in downloads) == (state == "success")
    assert ('aria-valuenow="100"' in markup) == (state == "success")
    if state == "partial":
        assert markup.count("研究摘要未通过核验") == 1
        assert not page.error
    if state == "success":
        assert "生成研究报告 (.pdf)" in [b.label for b in page.button]
        page.button(key="generate_pdf_report").click().run()
        assert not page.exception
        assert "下载研究报告 (.pdf)" in [b.proto.label for b in page.get("download_button")]
