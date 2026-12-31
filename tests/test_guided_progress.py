"""The sponsored progress meter must describe actual research events and failed phases."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.ui.analysis_job import execute, new_attempt, snapshot
from adaptive_document_agent.ui.processing_progress import ProcessingProgress
from adaptive_document_agent.ui.research_progress import milestone
from adaptive_document_agent.ui.sponsored_page import failure_message, progress_html
from tests.test_guided_report import Gateway, paper


def test_worker_drives_public_progress_on_the_real_fixed_outline_and_keeps_export_separate():
    attempt = new_attempt()
    ring = attempt["progress"]
    events = []
    ring.render = lambda: events.append((ring.stage_id, ring.percent, progress_html(ring)))
    execute(attempt, gateway_factory=Gateway, orchestrator_factory=DocumentOrchestrator,
            raw_pdf=paper(extra=3), scope_key="local", scope=None, analysis_focus="", cache=None,
            resume=None, presentation_budget=None, scope_usage=[], report_outline=load_outline("investment-review"))
    assert attempt["state"] == "complete", attempt.get("failure")
    assert events[0][0] == "pdf_reading" and events[0][1] > 0
    assert [v for _, v, _ in events] == sorted(v for _, v, _ in events)
    assert all(0 < v <= 90 and phase != "startup" for phase, v, _ in events)
    assert {"extraction", "discovery", "research_writing", "research_review"} <= {p for p, _, _ in events}
    assert any("1/1" in html and key == "discovery" for key, _, html in events)
    assert any("12/12" in html and key == "research_writing" for key, _, html in events)
    assert any("第 1 轮" in html and key == "research_review" for key, _, html in events)
    assert snapshot(attempt)["progress"]["percent"] == 90
    ring.update("Rendering and checking PowerPoint layout")
    assert ring.percent == 97
    ring.finish()
    assert ring.percent == 100 and "PPT 可下载" in progress_html(ring)


@pytest.mark.parametrize("event, phase, expected", [
    ("Reading PDF and extracting original tables for the requested research questions", "pdf_reading", "读取"),
    ("Extracting structured observations and binding numeric cells to original physical rows", "extraction", "提取"),
    ("Understanding document and locating evidence in 9 physical page groups", "discovery", "原文"),
    ("Writing analysis from checked source rows and passages (3/8)", "research_writing", "研究页"),
    ("Reviewing presentation source coverage, financial scope and decisions (pass 2)", "research_review", "复核"),
])
def test_failing_sponsored_stage_survives_polling_without_exposing_an_exception(event, phase, expected):
    ring = ProcessingProgress(None)
    ring.update(event)
    pct = ring.percent
    assert 0 < pct < 90 and ring.stage_id == phase
    ring.fail("untrusted <secret> diagnosis")
    restored = ProcessingProgress(None)
    restored.restore(ring.snapshot())
    restored.failure_hint = failure_message(None, "untrusted <secret> diagnosis")
    html = progress_html(restored)
    assert expected in html and f"{pct}%" in html and "secret" not in html and "可下载" not in html


def test_research_counts_are_event_based_and_repeat_reviews_do_not_restart_the_meter():
    clock = [100.]
    ring = ProcessingProgress(None, clock=lambda: clock[0])
    ring.update("Writing analysis from checked source rows and passages (1/5)")
    first = ring.percent
    clock[0] += 180
    ring.update("Writing analysis from checked source rows and passages (1/5)")
    assert ring.percent == first and ring.stage_started_at == 100
    ring.update("Writing analysis from checked source rows and passages (5/5)")
    assert ring.percent > first
    ring.update("Reviewing presentation source coverage, financial scope and decisions (pass 1)")
    review = ring.percent
    ring.update("Revising rejected evidence and preserving accepted sections: <untrusted>")
    assert "untrusted" not in progress_html(ring)
    ring.update("Writing analysis from checked source rows and passages (1/2)")
    assert ring.percent >= review and "1/2" in progress_html(ring)
    ring.update("Reviewing presentation source coverage, financial scope and decisions (pass 2)")
    assert review < ring.percent < 90
    assert "第 2 轮" in progress_html(ring)


@pytest.mark.parametrize("message", [
    "Writing analysis from checked source rows and passages (6/5)",
    "Checked source page groups (1/0)",
    "Checked source page groups (1/4) <img>",
    "Reviewing presentation source coverage, financial scope and decisions (pass 0)",
    "Reading PDF and extracting original tables for the requested research questions <script>",
])
def test_malformed_or_untrusted_stages_are_not_research_events(message):
    assert milestone(message) is None


def test_sponsored_failure_distinguishes_missing_text_from_scan_failure_and_conflicts():
    result = SimpleNamespace(failed_stage="document_discovery", failure_details={})
    assert "原文定位" in failure_message(result, "private error")
    result.failure_details.update(message="No readable source passages. Untrusted <text>")
    hint = failure_message(result, "")
    assert "OCR" in hint and "Untrusted" not in hint
    result.failed_stage = "extraction"
    result.failure_details.update(error_count=2, codes=["conflicting_values"], pages=[7, 9])
    hint = failure_message(result, "")
    assert "2 组数值冲突" in hint and "7、9" in hint and "Untrusted" not in hint


def test_partial_review_retains_stage_without_promising_a_cached_resume():
    attempt = new_attempt()
    execute(attempt, gateway_factory=lambda: Gateway(reject=True, always=True),
            orchestrator_factory=DocumentOrchestrator, raw_pdf=paper(), scope_key="local", scope=None,
            analysis_focus="", cache=None, resume=None, presentation_budget=None, scope_usage=[],
            report_outline=load_outline("investment-review"))
    state = snapshot(attempt)
    assert state["state"] == "partial" and state["result"].failed_stage == "research_review"
    assert 70 <= state["progress"]["percent"] < 90
    assert "new analysis" in state["failure"]["message"]
    assert "retained evidence" not in state["failure"]["message"]


def test_sponsored_upload_reports_source_conflicts_and_retains_download_on_rerun(monkeypatch, tmp_path):
    from io import BytesIO
    from pathlib import Path
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    from adaptive_document_agent.agent.guided import pipeline
    from adaptive_document_agent.services import export_readiness
    from adaptive_document_agent.services.llm import LLMSettings
    from adaptive_document_agent.ui import app
    from adaptive_document_agent.utils import timing
    from tests.test_guided_comparison import document, grid

    raw = paper()
    _, facts = document(grid([["Orders", "11", "12"], ["Orders", "11", "14"]]))
    gateway = Gateway()
    attempts = []
    monkeypatch.setenv("PUBLIC_DEPLOYMENT", "true")
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setattr(LLMSettings, "from_env", classmethod(lambda cls: cls()))
    monkeypatch.setattr(timing, "configure_timing_logging", lambda: None)
    monkeypatch.setattr(export_readiness, "check_export_readiness", lambda _: {"ready": True, "backend": "test"})
    monkeypatch.setattr(st, "file_uploader", lambda *a, **kw: BytesIO(raw))
    monkeypatch.setattr(app, "create_llm_client", lambda _: None)
    monkeypatch.setattr(app, "LLMGateway", lambda *a, **kw: gateway)
    monkeypatch.setattr(app, "_start_analysis_worker", lambda work: work())

    def extract(*args, **kwargs):
        attempts.append(1)
        return facts

    monkeypatch.setattr(pipeline.ObservationExtractor, "extract", extract)
    page = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py"), default_timeout=45)
    page.secrets["ipo_insight"] = dict(sponsored=True, openai_api_key="test-only-no-network")
    for _ in range(2):
        page.run()
        assert not page.exception
        assert page.radio[1].value == "16 页投资研究（中文）"
        assert attempts == [1] and not gateway.calls
        html = " ".join(m.value for m in page.markdown)
        assert "1 组数值冲突" in html and "PDF 第 1 页" in html and "12%" in html
        assert any("PDF 1 · Conflicting values for Orders" in line.value for line in page.text)
        retry, = [button for button in page.button if button.label == "重试分析"]
        assert "重新分析" in retry.help and "费用上限" in retry.help
        downloads = [item.label for item in page.get("download_button")]
        assert any("json" in name.lower() for name in downloads)
        assert all("pptx" not in name.lower() for name in downloads)
