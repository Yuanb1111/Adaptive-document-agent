"""Two-period source charts can share a row with the first of three long paragraphs."""
import io
import json

from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches
import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.edits import revision_layout
from adaptive_document_agent.agent.guided.display import page_content
from adaptive_document_agent.agent.guided.reading import Reading
from adaptive_document_agent.agent.guided.rows import row_choices
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import RowChoice
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.guided_typography import compact_chart_frames, displayed_exhibit_layout
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_interim_export import MixedGateway, mixed_paper


COMMENTS = (
    "截至2023年6月30日止六个月，销售额由上年同期的27,301千元增加至39,984千元，毛利由12,739千元增加至18,736千元。"
    "销售增加可能来自交付节奏改变。需结合订单的实际发货时间、合同中的验收要求和客户确认的收货记录，核实增量能否持续。",
    "经营支出由上年同期的18,013千元升至26,065千元。毛利不足以覆盖这些经营支出。判断费用是否会持续，要区分一次性的开支和每次新增订单都需要支付的成本。"
    "如果销售增长还要求公司扩大服务团队，需对照人员入职日期、合同安排和每个客户需要的服务量，确认相关支出是否会长期高于新增毛利。",
    "即使新增销售足以覆盖交付所需费用，公司也需要在客户付款之前支付部分采购款。要判断资金是否足够，应将每批产品的采购付款时间与客户实际付款时间对照，核实扩大销售后需要占用的现金。"
    "如果客户延迟验收，原定的付款日期也可能推迟。应先查看主要客户的合同条款、验收记录、付款凭证及其后实际回款，再评估这一风险。",
)


class CompactGateway(MixedGateway):
    comments = COMMENTS

    def generate_structured(self, messages, schema, **kwargs):
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "earnings":
            packet = json.loads(messages[1]["content"].split("\n")[1])
            grid = next(g for g in packet["grids"] if g["periods"] == ["6M2022", "6M2023"])
            page = reply.pages[0]
            page.rows.append(RowChoice(row=grid["choices"][3][0], label="经营支出"))
            page.headline = "毛利仍不足以覆盖经营支出"
            page.points.append(page.points[1].model_copy(deep=True))
            for p, label, text in zip(page.points, ("交付节奏", "费用压力", "付款与验收"), self.comments, strict=True):
                p.label, p.text, p.kind = label, text, "interpretation"
                p.references = list(packet["original"][0]["passages"])
        return reply


def sample(comments):
    content = mixed_paper(2)
    gateway = CompactGateway()
    gateway.comments = comments
    result = DocumentOrchestrator(gateway).analyse_pdf(
        content, report_outline=load_outline("investment-review"))
    return content, result


@pytest.mark.parametrize("comments", [COMMENTS, (COMMENTS[0], "核实交付条件。" * 19, "核实客户付款条件。" * 25)])
def test_small_chart_preserves_the_periods_amounts_and_clearances_with_two_comments_below(comments):
    content, result = sample(comments)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    page = next(p for p in report.pages if p.key == "earnings")
    section = next(s for s in report.outline.sections if s.key == page.key)
    item = page_content(section, page, Reading(result.document, report.scope),
                        row_choices(result.document, result.observations))
    layout = displayed_exhibit_layout(item)
    assert layout.fits and layout.two_below and layout.unit_width, layout
    hint = revision_layout(page.model_dump(), ["point_3"], title=section.title, chart_labels=6,
                           table_grid=item["grid"])
    assert hint["first_below_exhibit"] == 2 and hint["previous_lines"] == list(layout.lines)
    assert hint["shared_lines_for_editable_points"] == min(8, 14 - layout.lines[0]) - layout.lines[1]
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    slide = deck.slides[8]
    boxes = {s.name: s for s in slide.shapes}
    chart, = [s for s in slide.shapes if s.has_chart]
    assert chart.chart.chart_type == XL_CHART_TYPE.BAR_CLUSTERED
    assert chart.height >= Inches(1.98) - 1
    assert [c.label for c in chart.chart.plots[0].categories] == ["2022年上半年*", "2023年上半年"]
    assert list(chart.chart.series[2].values) == [-18013, -26065]
    unit, note = boxes["composed:unit"], boxes["composed:assurance"]
    assert unit.left + unit.width < note.left and note.top + note.height < chart.top
    assert "* 未经审计" in note.text
    assert chart.left + chart.width < boxes["composed:text-0"].left
    assert chart.top + chart.height < boxes["composed:label-1"].top
    for i, text in enumerate(comments):
        current = boxes[f"composed:text-{i}"]
        if i and comments != COMMENTS:
            label = boxes[f"composed:label-{i}"]
            assert label.left == Inches(.25) and label.width == Inches(1.49)
            assert label.left + label.width + Inches(.15) <= current.left + 2
            assert current.width == Inches(10.44) and current.left + current.width <= Inches(12.33) + 2
        assert current.text.replace("\v", "") == text
        assert current.text_frame.paragraphs[0].font.size.pt == 16
        below = boxes[f"composed:label-{i+1}"] if i < 2 else boxes["composed:footer"]
        assert current.top + current.height < below.top


def test_compact_chart_can_use_outer_margins_without_squeezing_the_lower_rows():
    comments = ("分项核实合同。" * 26, *COMMENTS[1:])
    content, result = sample(comments)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    page = next(p for p in report.pages if p.key == "earnings")
    section = next(s for s in report.outline.sections if s.key == page.key)
    item = page_content(section, page, Reading(result.document, report.scope),
                        row_choices(result.document, result.observations))
    layout = displayed_exhibit_layout(item)
    assert layout.two_below and layout.wide_side and layout.fits and layout.lines == (7, 3, 4)
    assert not any(f.fits for f in compact_chart_frames(comments, item["grid"], "费用压力", "付款与验收"))
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=content)))
    verify_guided_export(deck, result)
    boxes = {s.name: s for s in deck.slides[8].shapes}
    chart = boxes["chart:source"]
    assert chart.width >= Inches(5.67) - 1 and chart.left >= Inches(.25) - 1
    assert chart.left + chart.width + Inches(.15) <= boxes["composed:text-0"].left + 1
    assert chart.top + chart.height < boxes["composed:label-1"].top
    unit, note = boxes["composed:unit"], boxes["composed:assurance"]
    assert unit.left + unit.width < note.left and note.left + note.width <= chart.left + chart.width + Inches(.02)
    for i, original in enumerate(comments):
        body = boxes[f"composed:text-{i}"]
        assert body.text.replace("\v", "") == original and body.text_frame.paragraphs[0].font.size.pt == 16
        assert body.left + body.width <= deck.slide_width - Inches(.25)
        after = boxes[f"composed:label-{i+1}"] if i < 2 else boxes["composed:footer"]
        assert body.top + body.height < after.top


@pytest.mark.parametrize("bad", ["many", "note", "unit", "legend", "axis", "amount", "label"])
def test_compact_chart_requires_one_line_title_legend_unit_note_and_readable_labels(bad):
    grid = dict(periods=["2020年", "2021年"], unit="万元", note="未标注列不推定审计状态",
                series=[dict(label="销售", raw=["213", "290"]) for _ in range(3)])
    label = "付款"
    assert list(compact_chart_frames(COMMENTS, grid, label, "客户"))
    if bad == "many":
        grid["series"].append(grid["series"][0])
    elif bad == "note":
        grid["note"] *= 10
    elif bad == "unit":
        grid["unit"] *= 30
    elif bad == "legend":
        grid["series"][0]["label"] *= 25
    elif bad == "axis":
        grid["periods"][0] *= 6
    elif bad == "amount":
        grid["series"][0]["raw"][1] *= 12
    else:
        label *= 10
    assert not list(compact_chart_frames(COMMENTS, grid, label, "客户"))
    assert not list(compact_chart_frames(COMMENTS, grid, label, "客户", first_label="订单"))
