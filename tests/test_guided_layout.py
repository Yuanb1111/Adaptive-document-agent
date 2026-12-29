"""Synthesize dense comparative copy without varying the template's body type size."""
import io
import json

import pytest
from pptx import Presentation
from pptx.util import Inches

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.guided_typography import exhibit_layout, point_copy
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_interim_export import MixedGateway, mixed_paper


SHORT = ("截至2023年9月30日止六个月，销售额由上年同期的27,301千元增至39,984千元，"
         "但仍要核实新增订单是否可以撤销，并检查订单交付前的回款条件。")
LONG = ("同期毛利由12,739千元升至18,736千元，经营支出则由18,013千元增至26,065千元。"
        "即使销售增长，现有毛利仍不足以覆盖经营支出。需要核实新增的经营支出有多少将在订单交付后持续发生，"
        "并将实际回款与客户的解约条款对照，判断收入增长能否带来现金回流。若客户集中取消订单，新增毛利也可能下降。"
        "还应核实应收款的回收情况。")


class DenseGateway(MixedGateway):
    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and answer.pages[0].key == "earnings":
            packet = json.loads(messages[1]["content"].split("\n")[1])
            assert packet["topic_plan"]["earnings"]
            page = answer.pages[0]
            page.headline = "毛利增长仍未覆盖经营支出"
            page.points[0].label, page.points[1].label = "销售增长", "盈利条件"
            for p, text in zip(page.points, (SHORT, LONG)):
                p.text, p.kind = text, "interpretation"
                p.references = list(packet["original"][0]["passages"])
        if schema.__name__ in ("OutlineSourceReview", "OutlineDecisionReview"):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            if "earnings" in packet["requested"]:
                assert "earnings" not in packet["full_narrative"]
                view = packet["requested"]["earnings"]["visible"]
                assert [p["text"] for p in view["points"]] == [SHORT, LONG]
                assert view["grid"]["series"][0]["raw"] == ["27,301", "39,984"]
            else:
                view = packet["full_narrative"]["earnings"]
                assert view["points"] == [SHORT, LONG]
                assert view["exhibit"]["rows"][0][1:] == ["27,301", "39,984"]
                assert "values" not in view["exhibit"]
        return answer


def dense_report():
    content = mixed_paper(2, ("March 31,", "September 30,"))
    return content, DocumentOrchestrator(DenseGateway()).analyse_pdf(
        content, report_outline=load_outline("investment-review"))


def test_dense_chart_keeps_approved_copy_original_evidence_and_distinct_frames():
    content, result = dense_report()
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    slide = deck.slides[8]
    chart, = [s for s in slide.shapes if s.has_chart]
    boxes = {s.name: s for s in slide.shapes}
    layout = exhibit_layout([SHORT, LONG], "chart")
    assert layout.fits and layout.width > 4.68 and layout.lines[1] == 7
    assert Inches(5.8) < chart.width < Inches(6.85)
    assert chart.left + chart.width < boxes["composed:text-0"].left
    for i, text in enumerate((SHORT, LONG)):
        block = boxes[f"composed:text-{i}"]
        assert block.text == point_copy(text, True, width=layout.width)
        assert block.text.replace("\v", "") == text
        assert block.height >= Inches(.33 * layout.lines[i]) - 1
        assert block.text_frame.paragraphs[0].font.size.pt == 16
    top = boxes["composed:text-0"]
    assert top.top + top.height < boxes["composed:label-1"].top


def test_shared_space_has_a_hard_limit_in_both_orders_and_never_shrinks_a_table():
    layout = exhibit_layout([LONG, SHORT], "chart")
    assert layout.fits and layout.heights[0] > layout.heights[1]
    assert sum(layout.heights) == pytest.approx(4.27)
    assert exhibit_layout([SHORT, SHORT], "chart").extra == 0
    for display, pair in (("table", (SHORT, LONG)), ("chart", (LONG, LONG))):
        crowded = exhibit_layout(pair, display)
        assert not crowded.fits
        with pytest.raises(ValueError, match="shared line capacity"):
            _ = crowded.heights


class ThreeComments(MixedGateway):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineRoutes":
            next(r for r in reply.routes if r.key == "earnings").checks = [self.check]
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "earnings":
            draft = reply.pages[0]
            draft.headline = "毛利增长仍未覆盖经营支出"
            refs = list(json.loads(messages[1]["content"].split("\n")[1])["original"][0]["passages"])
            draft.points[0].label = "销售增长"
            draft.points[0].text = ("截至2023年9月30日止六个月，销售额为39,984千元，"
                                    "高于上年同期的27,301千元。")
            draft.points[1].label = "支出压力"
            draft.points[1].text = ("同期毛利由12,739千元升至18,736千元，经营支出由18,013千元增至26,065千元，"
                                    "现有毛利仍不足以覆盖经营支出。")
            draft.points[1].kind = "interpretation"
            for point in draft.points:
                point.references = refs
            draft.points.append(draft.points[1].model_copy(update={
                "label": "现金回收", "kind": "condition", "references": ["P4.1"],
                "text": "客户可以取消合同。判断销售增长能否带来持续回款，还须核实交付前的解约条款和实际回款记录。"}))
        return reply


def three_report():
    content = mixed_paper(2, ("March 31,", "September 30,"))
    return content, DocumentOrchestrator(ThreeComments()).analyse_pdf(
        content, report_outline=load_outline("investment-review"))


def test_three_comments_keep_separate_source_addresses_and_clear_the_footer():
    content, result = three_report()
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    slide = deck.slides[8]
    notes = json.loads(slide.notes_slide.notes_text_frame.text)
    assert len(notes["points"]) == 3 and notes["points"][2]["references"] == ["P4.1"]
    assert "cancellable" in notes["evidence"]["P4.1"]["text"]
    boxes = {s.name: s for s in slide.shapes}
    for j in range(3):
        body = boxes[f"composed:text-{j}"]
        following = boxes[f"composed:label-{j+1}" if j < 2 else "composed:footer"]
        assert body.top + body.height < following.top
        assert body.text_frame.paragraphs[0].font.size.pt == 16
    assert not exhibit_layout([LONG, LONG, LONG], "chart").fits
    assert not exhibit_layout([SHORT, SHORT, LONG], "table").fits


class FullWidthCondition(MixedGateway):
    """Preserve all the original labels, data columns and the third condition's separate source."""
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        packet = json.loads(messages[1]["content"].split("\n")[1])
        if schema.__name__ == "OutlineRoutes":
            for r in reply.routes:
                if r.key in {"earnings", "financials"}:
                    r.checks = [self.check]
        if schema.__name__ == "OutlineDraftCheck":
            for key in ("earnings", "financials"):
                align = packet["requested"][key]["audit_alignment"]
                mark, = align["printed_markers"]
                assert mark["period"] == "6M2022"
                assert mark["center_x_pt"] == pytest.approx(align["period_center_x_pt"]["6M2022"], abs=.1)
                assert mark["center_x_pt"] < align["period_center_x_pt"]["6M2023"]
        if schema.__name__ != "OutlineCopy" or reply.pages[0].key not in {"earnings", "financials"}:
            return reply
        page = reply.pages[0]
        page.headline = "毛利增加仍不足以抵销经营支出"
        refs = list(packet["original"][0]["passages"])
        page.points[0].text, page.points[0].label = SHORT, "销售与回款"
        page.points[1].text = ("同期毛利由12,739千元增至18,736千元，但经营支出也由18,013千元增至26,065千元。"
                               "新增毛利不足以弥补支出的增长，尚需核实这些支出能否下降。")
        page.points[1].label = "亏损原因"
        if page.display == "chart":
            page.points[1].text += "需要关注销售增长能否带来稳定的毛利。"
        for p in page.points:
            p.references = refs
            p.kind = "interpretation"
        page.points.append(page.points[-1].model_copy(update={
            "label": "验证条件", "references": [f"P{self.check}.1"], "kind": "condition",
            "text": ("客户有权取消合同。评估订单能否转化为可持续的销售收入，还需要核对客户的取消权何时失效，"
                     "并查验交付后的实际回款记录。")}))
        return reply


class ThreeLineCondition(FullWidthCondition):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ != "OutlineCopy" or reply.pages[0].key not in {"earnings", "financials"}:
            return reply
        page = reply.pages[0]
        page.points[0].text = ("截至2023年9月30日止六个月，销售额由上年同期的27,301千元升至39,984千元。"
                               "回款情况仍须核实。")
        page.points[2].text += ("如果合同终止后客户无须付款，订单金额就不能直接作为预计回款。"
                                "核实前应分别评估订单和现金流。")
        if page.display == "chart":
            grids = json.loads(messages[1]["content"].split("\n")[1])["grids"]
            series = next(g["choices"] for g in grids if g["periods"] == ["6M2022", "6M2023"])
            page.rows.append(page.rows[-1].model_copy(update={"row": series[-1][0], "label": "净亏损"}))
        return reply


def below_report(factory=FullWidthCondition):
    content = mixed_paper(2, ("March 31,", "September 30,"))
    return content, DocumentOrchestrator(factory()).analyse_pdf(
        content, report_outline=load_outline("investment-review"))


@pytest.mark.parametrize("factory, lines", [(FullWidthCondition, 2), (ThreeLineCondition, 3)])
def test_full_width_condition_keeps_unedited_text_and_original_amount_columns(factory, lines):
    content, result = below_report(factory)
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    for index in (7, 8):
        slide = deck.slides[index]
        boxes = {s.name: s for s in slide.shapes}
        notes = json.loads(slide.notes_slide.notes_text_frame.text)
        assert notes["points"][2]["references"] == ["P4.1"]
        page = result.guided_report.pages[index-1]
        for j, point in enumerate(page.points):
            assert boxes[f"composed:text-{j}"].text.replace("\v", "") == point.text
        label, body = boxes["composed:label-2"], boxes["composed:text-2"]
        assert label.top == body.top and body.width == Inches(9.09)
        assert len(body.text.split("\v")) == lines
        assert label.left + label.width < body.left
        assert body.text_frame.paragraphs[0].font.size.pt == 16
        assert body.top + body.height < boxes["composed:footer"].top
        exhibit, = [s for s in slide.shapes if s.has_chart or s.has_table]
        if exhibit.has_table:
            assert exhibit.width == pytest.approx(Inches(6.83), abs=5)
            assert len(exhibit.table.rows) == 6 and len(exhibit.table.columns) == 5
        assert exhibit.top + exhibit.height < boxes["composed:assurance"].top
        for name in ("composed:text-1", "composed:assurance"):
            obj = boxes[name]
            assert obj.top + obj.height < body.top
