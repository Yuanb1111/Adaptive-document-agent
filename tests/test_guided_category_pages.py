"""End-to-end category exhibits exercising real extraction, review packets, edit locks and export."""
import io
import json
from types import SimpleNamespace

import pymupdf
import pytest
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.draft_schema import draft_schema
from adaptive_document_agent.agent.guided.edits import proposed_edit
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import CategoryChoice, OutlineCopy, PageDraft, Point
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from adaptive_document_agent.services.qa_reporter import run_comprehensive_qa
from tests.test_guided_exhibits import TableGateway, financial_paper
from tests.test_guided_printed_figures import RANK, SCHEDULE


def illustrated_paper(extra=0, schedule=SCHEDULE):
    with pymupdf.open(stream=financial_paper(extra), filetype="pdf") as pdf:
        for text in [RANK, schedule.replace("• ", "1. ", 1).replace("• ", "2. ")]:
            pg = pdf.new_page()
            pg.insert_text((35, 60), text, fontname="cour", fontsize=10)
        return pdf.tobytes()


class CategoryGateway(TableGateway):
    def generate_structured(self, messages, schema, **kwargs):
        packet = json.loads(messages[1]["content"].split("\n")[1])
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineRoutes":
            for route in reply.routes:
                if route.key in packet["category_figures"]:
                    route.primary = packet["category_figures"][route.key][0]["pages"]
        if schema.__name__ == "OutlineCopy" and packet.get("category_options"):
            page = reply.pages[0]
            option, = packet["category_options"]
            rank = option["kind"] == "ranking"
            refs = option["references"]
            page.headline = "东部客运票务销售规模预计最大" if rank else "交通支出占预算多数"
            page.display = "chart"
            page.rows = []
            page.figure = CategoryChoice(option=option["id"], title="区域客运票务销售" if rank else "披露预算总额",
                                         labels=["西部", "东部", "中部"] if rank else ["交通", "场地"])
            points = ([("市场规模", "东部销售额预计继续领先，西部市场规模次之。"),
                       ("统计范围", "中部地区缺少可比基期数据，不能据此估算增速。")] if rank else
                      [("主要用途", "交通支出的预算高于场地支出。"),
                       ("执行进度", "预算分配无法证明实际付款进度。")])
            page.points = [Point(label=k, text=t, kind="interpretation", references=refs) for k, t in points]
        return reply


def sample(extra=0, schedule=SCHEDULE):
    pdf = illustrated_paper(extra, schedule)
    result = DocumentOrchestrator(CategoryGateway()).analyse_pdf(
        pdf, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    return pdf, result


def test_native_category_choice_is_scoped_and_cannot_supply_numbers():
    packet = dict(section=dict(key="topic"), grids=[], category_options=[dict(id="Fabcd12345678")],
                  original=[dict(page=9, passages={"P9.1": "A forecast comparison."})])
    schema = draft_schema(SimpleNamespace(supports_strict_schema=lambda s: True), OutlineCopy, packet)
    assert schema.wire_schema()["$defs"]["SelectedFigure"]["properties"]["option"]["const"] == "Fabcd12345678"
    model = dict(key="topic", display="chart", rows=[], headline="西部仍有增长空间",
                 points=[dict(label="规模", text="年度规模较小。", kind="fact", references=["P9.1"], source_names=[]),
                         dict(label="增长", text="增长有待兑现。", kind="condition", references=["P9.1"], source_names=[])],
                 evidence_note="比较", figure=dict(option="Fabcd12345678", title="客运", labels=["东", "西"]))
    schema.model_validate(dict(pages=[model]))
    for wrong in (dict(amounts=[1, 2]), dict(option="F123456789abc")):
        with pytest.raises(ValueError):
            schema.model_validate(dict(pages=[dict(model, figure=dict(model["figure"], **wrong))]))
    previous = PageDraft.model_validate(model)
    changed = previous.model_copy(deep=True)
    changed.figure.labels.reverse()
    assert proposed_edit(changed, previous.model_dump(), ["point_1"]).figure == previous.figure
    assert proposed_edit(changed, previous.model_dump(), ["labels"]).figure == changed.figure
    changed.figure.option = "F123456789abc"
    with pytest.raises(ValueError):
        proposed_edit(changed, previous.model_dump(), ["labels"])


@pytest.mark.parametrize("extra", [0, 3])
def test_two_distinct_native_charts_have_exact_visible_data_and_editable_workbooks(extra):
    pdf, result = sample(extra)
    assert [c.chart_type for c in result.charts if c.id in {"chart_proceeds", "chart_market"}] == [
        "horizontal_bar", "doughnut"]
    qa = run_comprehensive_qa(result, auto_repair=False)
    assert not qa.critical_errors, qa.critical_errors
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=pdf)))
    assert len(deck.slides) == 16
    for index, kind in [(5, XL_CHART_TYPE.BAR_CLUSTERED), (12, XL_CHART_TYPE.DOUGHNUT)]:
        slide = deck.slides[index]
        chart, *others = [s.chart for s in slide.shapes if s.has_chart]
        assert chart.chart_type == kind
        assert list(chart.series[0].values) == ([15, 45, 120] if index == 5 else [.60, .40])
        if index == 5:
            growth, = others
            assert growth.chart_type == XL_CHART_TYPE.BAR_CLUSTERED
            assert list(growth.series[0].values) == [.225, .414]
            assert [c.label for c in growth.plots[0].categories] == ["西部", "东部"]
            assert any(s.has_text_frame and s.text == "NA" for s in slide.shapes)
        else:
            assert not others
        notes = json.loads(slide.notes_slide.notes_text_frame.text)
        c = notes["figure"]["source"]
        assert c["items"][0]["source"]["page"] == (3 if index == 5 else 4)+extra
        assert all(k in notes["evidence"] for row in c["items"] for k in row["source"]["references"])
        assert c["total"]["amount"] in result.report_markdown
    verify_guided_export(deck, result)
    # Swapping labels while retaining the same words must fail even if the chart cache is intact.
    one, two = [next(s for s in deck.slides[12].shapes if s.name.endswith(f"figure-cat-{i}")) for i in (1, 2)]
    one.text_frame.paragraphs[0].text, two.text_frame.paragraphs[0].text = two.text, one.text
    with pytest.raises(ValueError, match="Category labels"):
        verify_guided_export(deck, result)
    result.guided_report.pages[11].figure.labels.reverse()
    with pytest.raises(ValueError, match="approval"):
        require_approved(result)


def test_incomplete_percentage_schedule_cannot_force_an_exhibit():
    _, result = sample(schedule=SCHEDULE.replace("40.0%", "37.0%"))
    assert result.guided_report.pages[11].display == "text"
    assert not any(c.chart_type == "doughnut" for c in result.charts)
