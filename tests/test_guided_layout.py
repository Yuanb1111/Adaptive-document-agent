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
            outline = load_outline("investment-review")
            assert packet["other_questions"] == {
                s.key: s.question for s in outline.research if s.key != packet["section"]["key"]}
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
                assert view["question"] == next(s.question for s in load_outline("investment-review").research
                                                if s.key == "earnings")
                assert view["points"] == [SHORT, LONG]
                assert view["exhibit"]["rows"][0][1:] == ["27,301", "39,984"]
                assert "values" not in view["exhibit"]
        return answer


def dense_report():
    content = mixed_paper(2, ("March 31,", "September 30,"))
    return content, DocumentOrchestrator(DenseGateway()).analyse_pdf(
        content, report_outline=load_outline("investment-review"))


def test_bounded_chart_rewrite_preserves_interim_values_through_review_and_export():
    from adaptive_document_agent.models import outline

    class FitGateway(DenseGateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                packet = json.loads(messages[1]["content"].split("\n")[1])
                assert packet["editable_fields"] == ["point_2"]
                assert packet["exhibit"]["series"][0]["raw"] == ["27,301", "39,984"]
                assert packet["previous"]["points"][0]["text"] == SHORT
                refs = packet["previous"]["points"][1]["references"]
                assert len(refs) > 1 and packet["fit_evidence"]["point_2"]["citations"] == refs
                with pytest.raises(ValueError):
                    schema(point_2=dict(text=LONG, additional_names=[], references=refs[1:]))
                self.proof = refs
                self.edits += 1
                return schema(point_2=dict(text=LONG, additional_names=[]))
            answer = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and answer.pages[0].key == "earnings":
                answer.pages[0].points[1].text += "还需再次确认客户解约及交付后回款的条件。" * 2
            if schema.__name__.endswith("Review"):
                for vote in answer.verdicts:
                    vote.finding = "verified"
            return schema.model_validate(answer.model_dump())

    gateway = FitGateway()
    content = mixed_paper(2, ("March 31,", "September 30,"))
    result = DocumentOrchestrator(gateway).analyse_pdf(content, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    assert gateway.edits == 1 and gateway.writes.count("earnings") == 1
    revised = next(p for p in result.guided_report.pages if p.key == "earnings")
    assert revised.points[1].references == gateway.proof and revised.points[1].text == LONG
    verify_guided_export(Presentation(io.BytesIO(build_presentation(result, source_pdf=content))), result)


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


class NineLineSide(ThreeLineCondition):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ != "OutlineCopy" or reply.pages[0].key not in {"earnings", "financials"}:
            return reply
        page = reply.pages[0]
        page.points[0].text += "要判断增长能否延续，还需检查新增订单的交付期限和客户验收条件。"
        page.points[1].text = ("同期毛利由12,739千元增至18,736千元。经营支出由18,013千元增至26,065千元，"
                               "净亏损由5,274千元扩大至7,329千元。经营支出高于毛利，须核实支出增加是否来自持续投入。")
        if page.display == "chart":
            page.points[1].text += "还需核对这些投入带来的销售回报，并了解客户的复购情况。"
        return reply


class TenLineSide(NineLineSide):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key in {"earnings", "financials"}:
            page = reply.pages[0]
            page.points[0].text += "延期验收还可能推迟客户付款。"
            if page.display == "chart":
                page.points[0].text += "还须查看后续回款证明。"
        return reply


class TwoBelow(TenLineSide):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "financials":
            a, b, c = reply.pages[0].points
            a.text += "应核对已交付部分的验收时间和开票日期，再评估账期是否延长。还需跟踪主要客户的实际付款时间。"
            b.label = "支出与毛利"
            b.text += "如果支出集中在开拓新市场，还要判断是否需要持续投入。"
            c.text += "若订单取消后已经投入的成本无法收回，除了销售收入，后续还须关注由此产生的损失。"
        return reply


class LongerFirstComment(TwoBelow):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "financials":
            reply.pages[0].points[0].text += "还需确认合同允许的退货期，以及退货是否影响已收款项。"
        return reply


def test_short_row_labels_can_share_space_without_shrinking_any_amount_column():
    from adaptive_document_agent.agent.guided.display import page_content
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.rows import row_choices
    from adaptive_document_agent.services.guided_typography import displayed_exhibit_layout
    pdf, result = below_report(LongerFirstComment)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    page = next(p for p in report.pages if p.key == "financials")
    item = page_content(report.outline.sections[7], page, Reading(result.document, report.scope),
                        row_choices(result.document, result.observations))
    frame = displayed_exhibit_layout(item)
    assert frame.two_below and frame.fits and frame.table_label_width
    assert frame.width > 4.68 and frame.lines[0] <= 7
    grid = item["grid"]
    for bad in (dict(unit="单位需要分行显示" * 3), dict(note="需分行解释的会计口径" * 16),
                dict(series=[dict(grid["series"][0], label="仅在说明完整的行名时具有可比性")])):
        assert not displayed_exhibit_layout(dict(item, grid={**grid, **bad})).fits
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=pdf)))
    verify_guided_export(deck, result)
    shapes = {s.name: s for s in deck.slides[7].shapes}
    table = shapes["table:source"]
    side = shapes["composed:text-0"]
    assert side.text.replace("\v", "") == page.points[0].text
    assert side.text_frame.paragraphs[0].font.size.pt == 16
    assert table.table.columns[0].width == Inches(frame.table_label_width)
    assert all(c.width == Inches(4.89 / len(grid["periods"])) for c in list(table.table.columns)[1:])
    assert Inches(.249) < table.left and table.left + table.width + Inches(.14) < side.left
    assert side.left + side.width < deck.slide_width - Inches(.249)
    assert table.top + table.height < shapes["composed:assurance"].top
    assert side.top + side.height < shapes["composed:label-1"].top
    assert shapes["composed:text-2"].top + shapes["composed:text-2"].height < shapes["composed:footer"].top


def test_two_wide_comments_require_single_line_cells_and_intact_labels():
    from adaptive_document_agent.agent.guided.edits import revision_layout
    from adaptive_document_agent.services.guided_typography import displayed_exhibit_layout
    from adaptive_document_agent.agent.guided.display import page_content
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.rows import row_choices
    pdf, result = below_report(TwoBelow)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    page = report.pages[6]
    item = page_content(report.outline.sections[7], page, Reading(result.document, report.scope),
                        row_choices(result.document, result.observations))
    fit = displayed_exhibit_layout(item)
    assert fit.two_below and fit.fits and fit.lines == (7, 3, 4)
    assert fit.is_below(1) and fit.is_below(2) and not fit.is_below(0)
    assert not displayed_exhibit_layout(dict(item, display="chart")).fits
    assert not displayed_exhibit_layout(dict(item, title="跨行标题" * 12)).fits
    grid = item["grid"]
    wide = dict(grid, periods=["本列必须完整保留跨行的期间"] + grid["periods"][1:])
    assert not displayed_exhibit_layout(dict(item, grid=wide)).fits
    too_long = [*item["points"][:2], dict(item["points"][-1], text=page.points[-1].text * 2)]
    assert not displayed_exhibit_layout(dict(item, points=too_long)).fits
    for fields, expected in [(["point_1"], 7), (["point_2"], 3), (["point_3"], 4), (["points"], 14)]:
        info = revision_layout(page.model_dump(), fields, title=item["title"], table_grid=grid)
        assert info["first_below_exhibit"] == 2 and info["shared_lines_for_editable_points"] == expected
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=pdf)))
    verify_guided_export(deck, result)
    objects = {s.name: s for s in deck.slides[7].shapes}
    table, note = objects["table:source"], objects["composed:assurance"]
    assert table.width == Inches(6.83) and table.height == Inches(2.10)
    assert table.top + table.height < note.top
    assert min(row.height for row in table.table.rows) >= Inches(.35)
    for i, point in enumerate(page.points):
        label, body = objects[f"composed:label-{i}"], objects[f"composed:text-{i}"]
        assert body.text.replace("\v", "") == point.text
        assert body.text_frame.paragraphs[0].font.size.pt == 16
        assert label.text == point.label and label.text_frame.paragraphs[0].font.size.pt == 18
        if i:
            assert body.top == label.top and body.left > label.left + label.width
            assert body.top > note.top + note.height and body.top > prior_end
        else:
            assert body.left > table.left + table.width
        prior_end = body.top + body.height
    assert prior_end + Inches(.09) < objects["composed:footer"].top


def test_ten_side_lines_and_three_below_keep_the_footer_and_qualification_clear():
    content, result = below_report(TenLineSide)
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    for i in (7, 8):
        page = result.guided_report.pages[i-1]
        texts = [p.text for p in page.points]
        layout = exhibit_layout(texts, page.display, title="经营表现", headline=page.headline,
                                last_label=page.points[-1].label, chart_labels=6)
        assert layout.single_spaced and layout.below and layout.fits and layout.lines == (5, 5, 3)
        assert not exhibit_layout(texts, "chart", title="经营表现", headline=page.headline, chart_labels=12).fits
        assert not exhibit_layout(texts, page.display, title="经营表现", headline=page.headline * 4).fits
        slide = deck.slides[i]
        boxes = {s.name: s for s in slide.shapes}
        exhibit, = [s for s in slide.shapes if s.has_chart or s.has_table]
        note = boxes["composed:assurance"]
        points = [boxes[f"composed:text-{n}"] for n in range(3)]
        for body, text in zip(points, texts):
            assert body.text.replace("\v", "") == text
            assert body.text_frame.paragraphs[0].line_spacing == 1.0
            assert body.text_frame.paragraphs[0].font.size.pt == 16
        assert exhibit.top + exhibit.height < note.top
        assert note.top + note.height < points[2].top
        assert points[1].top + points[1].height < points[2].top
        assert points[2].top + points[2].height + Inches(.09) < boxes["composed:footer"].top


def test_single_line_header_can_support_nine_side_lines_plus_three_below():
    from adaptive_document_agent.agent.guided.edits import revision_layout
    content, result = below_report(NineLineSide)
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    for index in (7, 8):
        page = result.guided_report.pages[index - 1]
        title = result.guided_report.outline.sections[index].title
        texts = [p.text for p in page.points]
        layout = exhibit_layout(texts, page.display, title=title, headline=page.headline,
                                last_label=page.points[-1].label, chart_labels=6)
        assert layout.fits and layout.below and layout.lines == (4, 5, 3) and layout.top_shift > 0
        assert not exhibit_layout(texts, page.display, title=title, headline="增长前提" * 12).fits
        hint = revision_layout(page.model_dump(), ["point_3"], title=title, chart_labels=6)
        assert hint["first_two_combined_max_lines"] == 10 and hint["shared_lines_for_editable_points"] == 4
        boxes = {s.name: s for s in deck.slides[index].shapes}
        bottom = boxes["composed:text-2"]
        for name in ("composed:text-1", "composed:assurance"):
            assert boxes[name].top + boxes[name].height < bottom.top
        assert bottom.top + bottom.height + Inches(.09) < boxes["composed:footer"].top
        for i, raw in enumerate(texts):
            box = boxes[f"composed:text-{i}"]
            assert box.text_frame.paragraphs[0].font.size.pt == 16 and box.text.replace("\v", "") == raw


class WideCondition(ThreeLineCondition):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key in {"earnings", "financials"}:
            condition = reply.pages[0].points[-1]
            condition.text = ("评估新增订单能否带来持续现金流，需要核对合同中约定的解约权、验收条件和客户付款时间。"
                              "若客户能在交付前取消合同，签约金额无法直接作为回款预测依据，还须检查订单的实际履约记录。"
                              "跟踪时应将合同约定与实际收款逐笔对照，确认差异的来源和可能持续的时间。")
        return reply


def test_only_a_short_label_can_lend_unused_width_to_a_three_line_condition():
    content, result = below_report(WideCondition)
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    for index in (7, 8):
        page = result.guided_report.pages[index-1]
        texts = [p.text for p in page.points]
        normal = exhibit_layout(texts, page.display)
        assert not normal.fits
        assert not exhibit_layout(texts, page.display, last_label="核对履约条件与持续回款").fits
        fit = exhibit_layout(texts, page.display, last_label=page.points[-1].label)
        assert fit.fits and fit.below and fit.lines[-1] == 3
        assert fit.width_for(2) > 9.09
        boxes = {s.name: s for s in deck.slides[index].shapes}
        label, body = boxes["composed:label-2"], boxes["composed:text-2"]
        assert label.left + label.width < body.left
        assert label.width >= Inches(1.2) and label.height == body.height
        assert body.left + body.width == pytest.approx(Inches(12.13), abs=3)
        assert body.top + body.height < boxes["composed:footer"].top
        assert body.text.replace("\v", "") == texts[2]
        assert body.text.count("\v") == 2
        assert body.text_frame.paragraphs[0].font.size.pt == 16
        assert label.text_frame.paragraphs[0].font.size.pt == 18


class FourLineCondition(WideCondition):
    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key in {"earnings", "financials"}:
            reply.pages[0].points[-1].text += "还应核实订单取消后，生产所用的材料能否转用于其他客户。"
        return reply


def test_four_line_comment_requires_space_below_the_actual_header_and_clear_of_footer():
    content, result = below_report(FourLineCondition)
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    for index in (7, 8):
        page = result.guided_report.pages[index-1]
        texts = [p.text for p in page.points]
        options = dict(last_label=page.points[-1].label, title="经营表现")
        assert not exhibit_layout(texts, page.display, headline="收入不足以覆盖支出" * 5, **options).fits
        fit = exhibit_layout(texts, page.display, headline=page.headline, **options)
        assert fit.fits and fit.below and fit.top_shift > 0 and fit.lines[2] == 4
        slide = deck.slides[index]
        boxes = {s.name: s for s in slide.shapes}
        body = boxes["composed:text-2"]
        assert body.text.count("\v") == 3 and body.text.replace("\v", "") == texts[2]
        assert body.text_frame.paragraphs[0].font.size.pt == 16
        subtitle = next(s for s in slide.shapes if s.has_text_frame and s.text == page.headline)
        exhibit, = [s for s in slide.shapes if s.has_chart or s.has_table]
        for first in [boxes["composed:label-0"], boxes.get("composed:unit", exhibit)]:
            assert first.top - subtitle.top - subtitle.height > Inches(.12)
        assert exhibit.top + exhibit.height < boxes["composed:assurance"].top
        for name in ("composed:text-1", "composed:assurance"):
            assert boxes[name].top + boxes[name].height < body.top
        assert body.top + body.height + Inches(.09) < boxes["composed:footer"].top


@pytest.mark.parametrize("counts", [(3, 3, 4), (4, 4, 3)])
def test_many_chart_labels_keep_the_full_height_and_use_measured_side_space(counts):
    from adaptive_document_agent.agent.guided.edits import revision_layout
    texts = ["顾客" * (11 * count) for count in counts]
    args = dict(last_label="收款条件", title="经营表现", headline="下游客户有权终止合同")
    layout = exhibit_layout(texts, "chart", chart_labels=12, **args)
    assert layout.fits and not layout.below and layout.lines == counts
    assert bool(layout.top_shift) == (sum(counts) == 11)
    assert 1.76 - layout.top_shift + sum(layout.heights) < 6.47
    assert all(h >= .45 + .33 * n for h, n in zip(layout.heights, counts))
    proposal = dict(display="chart", headline=args["headline"],
                    points=[dict(text=t, label="收款条件") for t in texts])
    hint = revision_layout(proposal, ["point_3"], title=args["title"], chart_labels=12)
    assert not hint["last_below_exhibit"] and hint["previous_lines"] == list(counts)
    assert hint["shared_lines_for_editable_points"] == 12 - sum(counts[:2])
    assert not layout.single_spaced
    if sum(counts) == 11:
        long = dict(args, headline="取决于交付与回款" * 6)
        assert not exhibit_layout(texts, "chart", chart_labels=12, **long).fits


DENSE_EXHIBIT = [
    "2023年销售额为87,901千元，毛利为38,981千元。判断增长能否持续，仍需核对合同能否撤销及客户验收时间。",
    "毛利是销售额扣除销售成本后的余额，不等于经营利润。2023年公司经营支出为(61,029)千元，毛利尚不能覆盖经营支出。即使公司继"
    "续扩大销售，若每张订单的交付成本也随之上升，新增毛利也可能无法弥补缺口。判断盈利条件，还需核实哪些支出会随销量变动。若支出主要来自业务扩张，应跟踪固定成本的分摊情况。",
    "账面收入不能替代实际回款。如果客户在交货前有权解约，判断现金能否回收还需对照交付、验收和收款记录。付款延迟会加大营运资金压力。",
]


def twelve_line_example(texts=DENSE_EXHIBIT):
    from tests.test_guided_exhibits import TableGateway, financial_paper
    from adaptive_document_agent.models.outline import RowChoice

    class Expanded(TableGateway):
        def generate_structured(self, messages, schema, **kwargs):
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "earnings":
                packet = json.loads(messages[1]["content"].split("\n")[1])
                page = reply.pages[0]
                page.headline = "毛利尚不能覆盖经营支出"
                page.rows.append(RowChoice(row=packet["grids"][0]["choices"][3][0], label="经营支出"))
                page.points.append(page.points[1].model_copy(deep=True))
                for point, label, text in zip(page.points, ["销售增长", "盈利条件", "回款限制"], texts):
                    point.label, point.text, point.kind = label, text, "interpretation"
                    point.references = list(packet["original"][0]["passages"])
            return reply

    pdf = financial_paper(2, fourth_year=True)
    return pdf, DocumentOrchestrator(Expanded()).analyse_pdf(pdf, report_outline=load_outline("investment-review"))


def test_three_comments_share_twelve_lines_only_with_a_measured_single_line_header():
    from adaptive_document_agent.agent.guided.edits import revision_layout
    args = dict(chart_labels=12, title="收入与盈利质量", headline="毛利尚不能覆盖经营支出")
    layout = exhibit_layout(DENSE_EXHIBIT, "chart", **args)
    assert layout.single_spaced and layout.lines == (3, 6, 3) and layout.fits and not layout.below
    assert 1.76 - layout.top_shift + sum(layout.heights) < 6.37
    assert not exhibit_layout(DENSE_EXHIBIT, "chart", chart_labels=12).fits
    assert not exhibit_layout(DENSE_EXHIBIT, "chart", **dict(args, headline="回款依赖验收条件" * 6)).fits
    longer = DENSE_EXHIBIT.copy()
    longer[1] += "尚需核实实际支付进度。" * 4
    assert not exhibit_layout(longer, "chart", **args).fits
    proposal = dict(display="chart", headline=args["headline"], points=[dict(text=t, label="收款") for t in DENSE_EXHIBIT])
    hint = revision_layout(proposal, ["point_2"], title=args["title"], chart_labels=12)
    assert hint["shared_lines_for_editable_points"] == hint["max_lines_per_point"][1] == 6


def test_twelve_line_fallback_preserves_the_full_chart_font_size_and_footer():
    pdf, result = twelve_line_example()
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=pdf)))
    verify_guided_export(deck, result)
    slide = deck.slides[8]
    objects = {s.name: s for s in slide.shapes}
    chart, = [s for s in slide.shapes if s.has_chart]
    assert chart.height == Inches(3.45)
    assert sum(len(series.values) for series in chart.chart.series) == 12
    for i, (text, lines) in enumerate(zip(DENSE_EXHIBIT, (3, 6, 3))):
        label, body = objects[f"composed:label-{i}"], objects[f"composed:text-{i}"]
        assert body.text.replace("\v", "") == text and body.text.count("\v")+1 == lines
        assert body.text_frame.paragraphs[0].font.size.pt == 16
        assert body.text_frame.paragraphs[0].line_spacing == 1.0
        assert label.top + label.height < body.top
        assert body.left > chart.left + chart.width
        if i < 2:
            assert body.top + body.height < objects[f"composed:label-{i+1}"].top
    assert body.top + body.height + Inches(.09) < objects["composed:footer"].top


def test_dense_chart_can_keep_a_whole_extra_sentence_at_native_size():
    texts = [*DENSE_EXHIBIT[:-1], DENSE_EXHIBIT[-1] + "需核查各订单的实际回款。"]
    pdf, result = twelve_line_example(texts)
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=pdf)))
    verify_guided_export(deck, result)
    slide = deck.slides[8]
    chart, = [shape for shape in slide.shapes if shape.has_chart]
    assert chart.height == Inches(3.45) and chart.width >= Inches(5.66)
    assert sum(len(s.values) for s in chart.chart.series) == 12
    boxes = {s.name: s for s in slide.shapes}
    for i, text in enumerate(texts):
        body = boxes[f"composed:text-{i}"]
        assert body.width == Inches(5.86) and body.left > chart.left + chart.width
        assert body.text.replace("\v", "") == text
        assert body.text_frame.paragraphs[0].font.size.pt == 16
        below = boxes[f"composed:label-{i+1}"] if i < 2 else boxes["composed:footer"]
        assert body.top + body.height < below.top


SIDE_COMMENTS = [*DENSE_EXHIBIT[:-1], DENSE_EXHIBIT[-1] + "需核查各订单的实际回款。" * 3]
THIRTEEN_LINES = [
    "销售额增长能否带来现金流，取决于客户验收和付款的时间。判断收入能否持续，要看合同可否撤销、客户是否已收到"
    "货物，以及公司有没有满足对方在交付前提出的所有条件。延期交付会推迟收入确认。",
    "销售规模的扩大未必能直接带来盈利。如果每张订单的交付成本继续上升，新增毛利也可能无法弥补经营支出的缺口。"
    "判断盈利条件，还需核实哪些支出会随销量变动。若支出主要来自业务扩张，应跟踪固定成本的分摊情况。公司还需要考虑扩张期间的人员开支。",
    "公司确认收入后仍需跟踪实际回款。如果客户在交货前有权解约，判断现金能否回收还需对照交付、验收和收款记录。"
    "付款延迟会加大营运资金压力，进而影响后续订单的交付。因此还要核对客户的付款条款。",
]


@pytest.mark.parametrize("comments, counts", [(SIDE_COMMENTS, (2, 6, 4)), (THIRTEEN_LINES, (4, 5, 4))])
def test_full_height_chart_can_reclaim_gutters_within_the_actual_template(comments, counts):
    from adaptive_document_agent.agent.guided.edits import revision_layout
    from adaptive_document_agent.agent.guided.display import page_content
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.rows import row_choices
    from adaptive_document_agent.services.guided_typography import displayed_exhibit_layout

    pdf, result = twelve_line_example(comments)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    page = next(p for p in report.pages if p.key == "earnings")
    section = next(s for s in report.outline.sections if s.key == page.key)
    item = page_content(section, page, Reading(result.document, report.scope),
                        row_choices(result.document, result.observations))
    layout = displayed_exhibit_layout(item)
    assert layout.fits and layout.wide_side and not layout.below and layout.lines == counts
    assert layout.compact_labels == (sum(counts) == 13)
    if layout.compact_labels:
        from dataclasses import replace
        from adaptive_document_agent.services.guided_typography import extended_side_frame
        for labels in ((), ["", "项目", "验收"], ["合同条款" * 10, "项目", "验收"]):
            assert not extended_side_frame(comments, "chart", item["grid"], labels=labels).fits
        for invalid in [(4, 6, 4), (7, 3, 3)]:
            assert not replace(layout, lines=invalid).fits
        assert not replace(layout, top_shift=0.).fits
    hint = revision_layout(page.model_dump(), ["point_2"], title=section.title, chart_labels=12,
                           table_grid=item["grid"])
    assert hint["previous_lines"] == list(layout.lines)
    assert hint["shared_lines_for_editable_points"] == counts[1]
    assert hint["paragraph_guidance"]["point_2"]["aim_lines"] == counts[1]
    assert hint["paragraph_guidance"]["point_2"]["aim_characters"] >= len(comments[1])
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=pdf)))
    verify_guided_export(deck, result)
    slide = deck.slides[8]
    chart, = [s for s in slide.shapes if s.has_chart]
    assert chart.height == Inches(3.45) and chart.width >= Inches(5.66)
    assert chart.left >= Inches(.25) and sum(len(s.values) for s in chart.chart.series) == 12
    objects = {s.name: s for s in slide.shapes}
    for i, original in enumerate(comments):
        box = objects[f"composed:text-{i}"]
        label = objects[f"composed:label-{i}"]
        assert label.text_frame.paragraphs[0].font.size.pt == 18
        assert label.top >= Inches(1.35) and label.top + label.height < box.top
        assert box.height >= Inches(.30 * counts[i]) - 1
        assert box.text.replace("\v", "") == original
        assert box.text_frame.paragraphs[0].font.size.pt == 16
        assert box.left + box.width <= deck.slide_width - Inches(.25)
        assert box.left >= chart.left + chart.width + Inches(.149)
        after = objects[f"composed:label-{i+1}"] if i < 2 else objects["composed:footer"]
        assert box.top + box.height < after.top
    assert box.top + box.height + Inches(.1) < objects["composed:footer"].top
    box.left = deck.slide_width - box.width + 1
    with pytest.raises(ValueError, match="outside the slide"):
        verify_guided_export(deck, result)
