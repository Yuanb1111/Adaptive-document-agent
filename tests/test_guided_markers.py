"""Physical markers are part of a printed grid and never become numeric observations."""
import io
import json

import pymupdf
import pytest
from pptx import Presentation

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.printed_markers import MarkerRow, align_printed_rows
from adaptive_document_agent.agent.guided.rows import row_choices, check_exhibit
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import RowChoice
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_exhibits import TableGateway, financial_paper


def marked_paper(line=("Royalties", "-", "-", "-")):
    with pymupdf.open(stream=financial_paper(), filetype="pdf") as pdf:
        pg = pdf[0]
        for x, val in zip([50, 245, 340, 440], line):
            pg.insert_text((x, 340), val)
        return pdf.tobytes()


class MarkerGateway(TableGateway):
    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and answer.pages[0].key == "financials":
            grid = json.loads(messages[1]["content"].split("\n")[1])["grids"][0]
            row, name, raw = grid["table_only"][0]
            assert name == "Royalties" and raw == ["-"] * 3
            answer.pages[0].rows = [RowChoice(row=row, label="特许权费"), *answer.pages[0].rows[:4]]
        return answer


def test_dash_only_row_is_printed_verbatim_but_never_plotted_or_imputed():
    result = DocumentOrchestrator(MarkerGateway()).analyse_pdf(
        marked_paper(), report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result)))
    verify_guided_export(deck, result)
    rows = row_choices(result.document, result.observations)
    marker, = [r for r in rows.values() if isinstance(r, MarkerRow)]
    assert not marker.chartable and marker.values() == []
    assert all(c.id is None and c.unit_scale is None for c in marker.cells)
    assert all(o.raw_value != "-" for o in result.observations)
    slide = next(s for s in deck.slides if any(t.has_table and t.table.cell(1, 0).text == "特许权费"
                                                for t in s.shapes))
    table = next(t.table for t in slide.shapes if t.has_table)
    assert [table.cell(1, j).text for j in range(1, 4)] == ["-"] * 3
    notes = json.loads(slide.notes_slide.notes_text_frame.text)["series"][0]
    assert notes["table_only"] and notes["raw"] == ["-"] * 3
    assert "Royalties" in notes["printed_row"]
    report = result.guided_report
    page = next(p for p in report.pages if p.key == "financials").model_copy(deep=True)
    section = next(s for s in report.outline.sections if s.visual == "chart")
    page.display = "chart"
    page.rows = page.rows[:2]
    with pytest.raises(ValueError, match="chartable"):
        check_exhibit(section, page, rows, set(report.scope))
    page.display, page.rows = "table", page.rows[:1]
    with pytest.raises(ValueError, match="numeric row"):
        check_exhibit(section, page, rows, set(report.scope))
    source = next(p for p in result.document.pages if p.page_number == marker.page)
    original = source.text
    source.text = original.replace("Royalties", "Anything else")
    assert marker.id not in row_choices(result.document, result.observations)
    source.text = original
    table = next(t for t in source.tables if t.table_id == marker.source)
    table.rows[marker.cells[0].row_id].cells[marker.cells[0].column_id] = ""
    assert marker.id not in row_choices(result.document, result.observations)


class PartialRowGateway(TableGateway):
    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and answer.pages[0].key == "financials":
            grids = json.loads(messages[1]["content"].split("\n")[1])["grids"]
            numeric, = [c for g in grids for c in g["choices"] if c[1] == "Licensing"]
            assert numeric[2] == ["7,510", "8,032"]
            assert grids[0]["table_only"][0][2] == ["-", *numeric[2]]
            entry = RowChoice(row=numeric[0], label="许可费")
            answer.pages[0].rows = [entry, *answer.pages[0].rows[:4]]
        return answer


def test_mixed_row_restores_only_printed_dashes_before_review_and_export():
    result = DocumentOrchestrator(PartialRowGateway()).analyse_pdf(
        marked_paper(["Licensing", "-", "7,510", "8,032"]), report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    report = result.guided_report
    rows = row_choices(result.document, result.observations)
    page = next(p for p in report.pages if p.key == "financials").model_copy(deep=True)
    printed = rows[page.rows[0].row]
    assert isinstance(printed, MarkerRow) and not printed.values()
    assert printed.id.startswith("D")
    numeric, = [r for r in rows.values() if r.cells == printed.cells[1:]]
    assert printed.cells[0].id is None and numeric.values() == [7510, 8032]
    deck = Presentation(io.BytesIO(build_presentation(result)))
    verify_guided_export(deck, result)
    slide = next(s for s in deck.slides if any(t.has_table and t.table.cell(1, 0).text == "许可费"
                                                for t in s.shapes))
    table = next(t.table for t in slide.shapes if t.has_table)
    assert [table.cell(1, j).text for j in range(1, 4)] == ["-", "7,510", "8,032"]
    notes = json.loads(slide.notes_slide.notes_text_frame.text)["series"][0]
    assert notes["table_only"] and "Licensing" in notes["printed_row"]
    assert [c["id"] for c in notes["coordinates"]] == [None, *(c.id for c in numeric.cells)]
    assert [c["scale"] for c in notes["coordinates"]] == [None, 1000, 1000]
    section = next(s for s in report.outline.sections if s.visual == "chart")
    page.display, page.rows = "chart", page.rows[:2]
    with pytest.raises(ValueError, match="chartable"):
        check_exhibit(section, page, rows, set(report.scope))
    page.rows[0] = RowChoice(row=numeric.id, label="许可费")
    align_printed_rows(page, rows)
    assert page.rows[0].row == numeric.id
    page.display = "table"
    for observations in ([o for o in result.observations if o.id != numeric.cells[0].id],
                         [*result.observations, numeric.cells[0]]):
        assert not any(isinstance(r, MarkerRow) for r in row_choices(result.document, observations).values())
    altered = {key: r for key, r in rows.items() if r is not printed}
    align_printed_rows(page, altered)
    with pytest.raises(ValueError, match="one original table"):
        check_exhibit(section, page, altered, set(report.scope))


def test_partial_row_before_a_dash_only_row_does_not_change_the_existing_marker_identifier():
    with pymupdf.open(stream=marked_paper(["Licensing", "-", "7,510", "8,032"]), filetype="pdf") as pdf:
        for x, val in zip([50, 245, 340, 440], ["Royalties", "-", "-", "-"]):
            pdf[0].insert_text((x, 360), val)
        content = pdf.tobytes()
    result = DocumentOrchestrator(TableGateway()).analyse_pdf(
        content, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    rows = row_choices(result.document, result.observations)
    assert rows["M1"].series == "Royalties"
    assert rows["D1"].series == "Licensing"
    assert rows["R1"].catalog()["series"] == "Sales"
