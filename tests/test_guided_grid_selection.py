"""Repeated statements must be reselected by the author, including printed dashes."""
from dataclasses import replace
import io
import json

import pymupdf
import pytest
from pptx import Presentation

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.grid_selection import grid_groups, grid_conflict
from adaptive_document_agent.agent.guided.rows import row_choices, check_exhibit
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import RowChoice
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_exhibits import TableGateway
from tests.test_guided_markers import marked_paper


class ReprintGateway(TableGateway):
    def __init__(self):
        super().__init__()
        self.attempts = []

    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineRoutes":
            next(r for r in answer.routes if r.key == "financials").checks = [self.primary + 2]
        if schema.__name__ != "OutlineCopy" or answer.pages[0].key != "financials":
            return answer
        packet = json.loads(messages[1]["content"].split("\n")[1])
        first, second = packet["grids"]
        assert first["grid_id"] != second["grid_id"]
        page = answer.pages[0]
        original = first["table_only"][0][0]
        reprinted = second["table_only"][0][0]
        if not self.attempts:
            assert len(messages) == 2
            marker = reprinted
        else:
            failure = json.loads(messages[-1]["content"].split("\n")[1])
            assert failure["previous"]["pages"][0]["rows"][0]["row"] == reprinted
            assert "You mixed " in failure["error"]
            assert all(f'{g["grid_id"]} (PDF {g["page"]})' in failure["error"] for g in (first, second))
            assert "[" + ", ".join([original, *(row.row for row in page.rows[:4])]) + "]" in failure["error"]
            marker = original
        self.attempts.append(marker)
        page.rows = [RowChoice(row=marker, label="特许权费"), *page.rows[:4]]
        return answer


@pytest.fixture(scope="module")
def reprinted():
    with pymupdf.open(stream=marked_paper(), filetype="pdf") as pdf:
        pdf.fullcopy_page(0)
        content = pdf.tobytes()
    gateway = ReprintGateway()
    result = DocumentOrchestrator(gateway).analyse_pdf(content, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    assert len(gateway.attempts) == len(set(gateway.attempts)) == 2
    rows = row_choices(result.document, result.observations)
    report = result.guided_report
    page = next(p for p in report.pages if p.key == "financials")
    assert page.rows[0].row == gateway.attempts[1]
    assert {rows[c.row].page for c in page.rows} == {1}
    return result, rows, page


def test_retry_and_notes_are_bound_to_one_physical_grid(reprinted):
    result, rows, page = reprinted
    section = next(s for s in result.guided_report.outline.sections if s.key == page.key)
    changed = page.model_copy(deep=True)
    other = next(r for r in rows.values() if r.page == 3 and r.catalog()["series"] == "Royalties")
    changed.rows[0].row = other.id
    with pytest.raises(ValueError, match="only supplied row IDs"):
        check_exhibit(section, changed, rows, {1})
    with pytest.raises(ValueError, match="You mixed"):
        check_exhibit(section, changed, rows, {1, 3})
    assert changed.rows[0].row == other.id
    deck = Presentation(io.BytesIO(build_presentation(result)))
    notes = json.loads(deck.slides[7].notes_slide.notes_text_frame.text)
    assert {s["page"] for s in notes["series"]} == {1}
    assert notes["series"][0]["raw"] == ["-"] * 3
    last = {s.name: s for s in deck.slides[-1].shapes}
    method = last["composed:method"]
    assert method.top + method.height < last["composed:topic-0"].top


@pytest.mark.parametrize("mismatch", ["ambiguity", "raw", "audit", "currency", "period"])
def test_no_cross_grid_suggestion_for_ambiguous_or_different_cells(reprinted, mismatch):
    _, rows, page = reprinted
    first, second = grid_groups(rows, {1, 3}).values()
    foreign = second[0]
    own = first[0]
    other = first[1]
    # The second table has no row for the second selected measure in this fixture subset.
    candidates = {r.id: r for r in (own, other, foreign)}
    assert "Single-grid" in grid_conflict(candidates, {1, 3}, [foreign, other], "table")
    if mismatch == "ambiguity":
        candidates["R1000"] = replace(own, id="R1000")
    else:
        updates = dict(raw=dict(raw_value="44,124"), audit=dict(audited_status="unaudited"),
                       currency=dict(currency="USD"), period=dict(period="FY1997"))
        changed = own.cells[0].model_copy(update=updates[mismatch])
        candidates[own.id] = replace(own, cells=(changed, *own.cells[1:]))
    message = grid_conflict(candidates, {1, 3}, [foreign, other], "table")
    assert "Single-grid" not in message and "Re-read one grid" in message
