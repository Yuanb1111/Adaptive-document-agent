"""Two real PDF layouts with mixed annual and interim periods. Offline model fixtures only."""
import io
import json

import pymupdf
import pytest
from pptx import Presentation

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_exhibits import TableGateway
from tests.test_guided_report import paper


def mixed_paper(extra=0, closing=("December 31,", "June 30,")):
    with pymupdf.open(stream=paper(extra), filetype="pdf") as pdf:
        pg = pdf[extra]

        def center(x, y, label, size=10):
            pg.insert_text((x - pymupdf.get_text_length(label, fontsize=size)/2, y), label, fontsize=size)

        pg.insert_text((50, 140), "STATEMENT OF OPERATIONS")
        center(270, 170, "For the years ended")
        center(430, 170, "For the six months ended")
        center(270, 186, closing[0])
        center(430, 186, closing[1])
        xs = [230, 310, 390, 470]
        for x, year in zip(xs, ["2021", "2022", "2022", "2023"]):
            center(x, 205, year)
        center(340, 223, "(RMB in thousands)")
        center(390, 238, "(Unaudited)", 8)
        values = [
            ["Sales", "44,123", "52,187", "27,301", "39,984"],
            ["Cost of sales", "(22,301)", "(23,820)", "(14,562)", "(21,248)"],
            ["Gross profit", "21,822", "28,367", "12,739", "18,736"],
            ["Operating expenses", "(33,122)", "(40,582)", "(18,013)", "(26,065)"],
            ["Net losses", "(11,300)", "(12,215)", "(5,274)", "(7,329)"],
        ]
        for i, row in enumerate(values):
            y = 258 + 20 * i
            pg.insert_text((50, y), row[0])
            for x, val in zip(xs, row[1:]):
                center(x, y, val)
        return pdf.tobytes()


class MixedGateway(TableGateway):
    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ != "OutlineCopy" or not (draft := answer.pages[0]).rows:
            return answer
        request = json.loads(messages[1]["content"].split("\n")[1])
        groups = request["grids"]
        lookup = {row[0]: i for i, row in enumerate(groups[0]["choices"])}
        columns = groups[0] if draft.display == "table" else next(
            grid for grid in groups if grid["periods"] == ["6M2022", "6M2023"])
        for choice in draft.rows:
            choice.row = columns["choices"][lookup[choice.row]][0]
        date = columns["period_ends"][-1].split("-")
        draft.points[0].text = (f"截至{date[0]}年{int(date[1])}月{int(date[2])}日止六个月，"
                                "销售额由上年同期的27,301千元增至39,984千元。")
        return answer


@pytest.mark.parametrize("closing", ["June 30,", "September 30,"])
def test_interim_audit_marker_must_match_one_printed_column_and_an_amount_in_its_row(closing):
    from adaptive_document_agent.agent.guided.point_edit import CommentError
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.rows import row_choices
    from adaptive_document_agent.agent.guided.writer import PageError, check_page
    result = DocumentOrchestrator(MixedGateway()).analyse_pdf(
        mixed_paper(2, ("December 31,", closing)), report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    report = result.guided_report
    draft = next(p for p in report.pages if p.key == "earnings")
    section = next(s for s in report.outline.sections if s.key == draft.key)
    reading = Reading(result.document, report.scope)
    rows = row_choices(result.document, result.observations)
    point = draft.points[0]
    point.references = list(reading.by_page[3])
    point.text = "2022年上半年（未经审计）销售额27,301千元，2023年同期为39,984千元。"
    if closing != "June 30,":
        with pytest.raises(ValueError, match="audit status"):
            check_page(section, draft, reading, rows, set(report.scope))
        return
    check_page(section, draft, reading, rows, set(report.scope))
    invalid = draft.model_copy(deep=True)
    invalid.points[0].text = "两期均未经审计。"
    with pytest.raises(CommentError, match="audit status") as rejected:
        check_page(section, invalid, reading, rows, set(report.scope))
    assert rejected.value.field == "point_1"
    invalid.points[1].label = "已经审计"
    with pytest.raises(PageError, match="Point 2 label"):
        check_page(section, invalid, reading, rows, set(report.scope))
    invalid = draft.model_copy(deep=True)
    invalid.headline = "两期均未经审计"
    with pytest.raises(PageError, match="audit status"):
        check_page(section, invalid, reading, rows, set(report.scope))
    for invalid in ["2022年上半年（未经审计）销售额39,984千元。",
                    "2023年上半年（未经审计）销售额39,984千元。",
                    "2022年上半年（已经审计）销售额27,301千元。",
                    "2022年上半年和2023年上半年均未经审计，销售额为27,301千元及39,984千元。",
                    "截至2023年6月30日止六个月未经审计，销售额39,984千元。",
                    "两期均未经审计。"]:
        point.text = invalid
        with pytest.raises(ValueError, match="audit status"):
            check_page(section, draft, reading, rows, set(report.scope))
    point.text = "2022年上半年（未经审计）销售额27,301千元。"
    point.references = []
    with pytest.raises(ValueError, match="audit status"):
        check_page(section, draft, reading, rows, set(report.scope))


@pytest.mark.parametrize("offset,closing,annual,interim", [
    (1, ("December 31,", "June 30,"), "年", "年上半年"),
    (6, ("March 31,", "September 30,"), "财年", "年中期"),
])
def test_printed_annual_and_interim_headings_survive_native_export(offset, closing, annual, interim):
    report = DocumentOrchestrator(MixedGateway()).analyse_pdf(
        mixed_paper(offset, closing), report_outline=load_outline("investment-review"))
    assert is_complete(report), report.failure_details
    deck = Presentation(io.BytesIO(build_presentation(report)))
    headers = ["2021" + annual, "2022" + annual, "2022" + interim + "*", "2023" + interim]
    table_count = chart_count = 0
    for slide in deck.slides:
        for shape in slide.shapes:
            if not (shape.has_chart or shape.has_table):
                continue
            notes = json.loads(slide.notes_slide.notes_text_frame.text)
            entry = notes["series"][0]
            assert entry["page"] == offset + 1
            assert entry["header_references"] == [f"P{offset+1}.1"]
            assert all(s in entry["printed_header"] for s in closing)
            assert entry["assurance"][-2:] == ["unaudited", "unknown"]
            alignment = entry["audit_alignment"]
            mark, = alignment["printed_markers"]
            assert mark["period"] == "6M2022" and mark["text"] == "(Unaudited)"
            assert alignment["period_center_x_pt"]["6M2022"] == pytest.approx(mark["center_x_pt"], abs=.1)
            assert alignment["period_center_x_pt"]["6M2023"] > mark["center_x_pt"]
            text = next(s.text for s in slide.shapes if s.name == "composed:assurance")
            if interim == "年中期":
                assert "中期为截至9月30日止六个月" in text
            if shape.has_table:
                table_count += 1
                assert [cell.text for cell in shape.table.rows[0].cells][1:] == headers
                assert entry["periods"] == ["FY2021", "FY2022", "6M2022", "6M2023"]
                assert entry["raw"] == ["44,123", "52,187", "27,301", "39,984"]
                if annual == "财年":
                    assert "财年截至3月31日" in text
                    first, second = text.split("\v")
                    assert first.startswith("* 未经审计") and first.endswith("。")
                    assert "中期为截至9月30日止六个月" in second
            else:
                chart_count += 1
                assert [c.label for c in shape.chart.plots[0].categories] == headers[-2:]
                assert entry["periods"] == ["6M2022", "6M2023"]
                assert entry["period_ends"][-1] == ("2023-06-30" if interim == "年上半年" else "2023-09-30")
    assert (table_count, chart_count) == (1, 4)
