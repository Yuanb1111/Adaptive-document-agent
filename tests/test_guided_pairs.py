"""The second chart must be as auditable as the first one."""
from io import BytesIO
import json

from pptx import Presentation
import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.edits import proposed_edit
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.paired_layout import choose_pair, frame_for
from adaptive_document_agent.services.paired_render import pair_geometry
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.guided_rehearsal import RehearsalGateway, rehearsal_paper


def test_longer_finding_gets_a_wider_column_without_changing_any_copy_or_leaking_into_the_note():
    labels = ["存量", "受限范围", "新增条件"]
    copy = ["该地区已启动试点，仍需核对实际进度。" * 3,
            "这一地区设有年度上限，试点结束后还需重新确认准入资格，无法保证自动展期。" * 3,
            "尚未披露详细的分地区安排。" * 3]
    points = [dict(label=k, text=t) for k, t in zip(labels, copy, strict=True)]
    rows = [dict(label=k, raw=["1", "2", "3"], values=[1, 2, 3]) for k in ("在营场地", "已签场地")]
    item = dict(title="项目进度", display="chart", headline="存量和签约进度", points=points,
                grid=dict(periods=["2001年", "2002年", "2003年"], unit="个", note="仅统计境内。", series=rows))
    choose_pair(item)
    assert item.get("pair") == "measures"
    frame = frame_for(item, "measures")
    assert frame.size >= 14 and frame.widths[1] > max(frame.widths[0], frame.widths[2])
    assert [t.replace("\v", "") for t in frame.copies] == copy
    bounds, captions = pair_geometry(item)
    assert len(bounds) == 2
    boxes = [cap.bounds for cap in captions if cap.key.startswith("copy-")]
    assert len(boxes) == 3
    for i, (x, y, w, h) in enumerate(boxes):
        assert x + w <= 12.23 and y + h <= 6.0751
        if i:
            assert x - sum(boxes[i-1][::2]) >= .259
    # When a single unbreakable name is too wide we must fall back, never crop it.
    points[1]["text"] = "X" * 123
    item.pop("pair")
    choose_pair(item)
    assert "pair" not in item


@pytest.fixture(scope="module")
def paired():
    pdf = rehearsal_paper(extra=4)
    report = DocumentOrchestrator(RehearsalGateway(reject=True)).analyse_pdf(
        pdf, report_outline=load_outline("investment-review"))
    assert is_complete(report), report.failure_details
    return report, build_presentation(report, source_pdf=pdf)


def test_three_pairs_match_real_plans_notes_and_independent_workbooks(paired):
    report, payload = paired
    deck = Presentation(BytesIO(payload))
    plans = {c.id: c for c in report.charts}
    for idx in (5, 10, 12):
        slide = deck.slides[idx]
        page = report.presentation_plan.slides[idx]
        assert len(page.chart_ids) == sum(s.has_chart for s in slide.shapes) == 2
        first, second = (plans[k] for k in page.chart_ids)
        assert not set(first.observation_ids) & set(second.observation_ids)
        assert first.observation_ids + second.observation_ids == page.observation_ids
    notes = json.loads(deck.slides[12].notes_slide.notes_text_frame.text)
    assert notes["figure"]["source"]["parent_index"] == 0
    assert [r["amount"] for r in notes["figure"]["source"]["children"]] == ["32.0", "16.0"]
    assert [r["rate"] for r in notes["figure"]["source"]["children"]] == ["40.0%", "20.0%"]
    assert notes["figure"]["selection"]["detail_labels"] == ["购置客车", "车辆维护"]
    assert "购置客车 | 40.0% | 32.0" in report.report_markdown
    first, detail = [s.chart for s in deck.slides[12].shapes if s.has_chart]
    assert list(first.series[0].values) == [.60, .25, .10, .05]
    assert list(detail.series[0].values) == [16, 32]
    verify_guided_export(deck, report)


@pytest.mark.parametrize("page", [5, 10, 12])
def test_missing_companion_is_never_silently_accepted(paired, page):
    report, payload = paired
    deck = Presentation(BytesIO(payload))
    _, second = [s for s in deck.slides[page].shapes if s.has_chart]
    second.element.getparent().remove(second.element)
    with pytest.raises(ValueError, match="exhibit"):
        verify_guided_export(deck, report)


def test_relabel_cannot_remove_the_second_chart_or_swap_printed_amounts(paired):
    report, payload = paired
    draft = next(p for p in report.guided_report.pages if p.key == "proceeds")
    changed = draft.model_copy(deep=True)
    changed.figure.detail_labels = []
    with pytest.raises(ValueError, match="printed block"):
        proposed_edit(changed, draft.model_dump(), ["labels"])
    deck = Presentation(BytesIO(payload))
    cells = [s for s in deck.slides[12].shapes if s.name.startswith("composed:figure-sum-")]
    a, b = cells
    a.text_frame.paragraphs[0].text, b.text_frame.paragraphs[0].text = b.text, a.text
    with pytest.raises(ValueError, match="Category labels"):
        verify_guided_export(deck, report)
