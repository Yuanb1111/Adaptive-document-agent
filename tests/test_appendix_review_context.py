"""A disputed clause has a narrower context than the independent final review."""
from types import SimpleNamespace

from adaptive_document_agent.agent.appendix_review_context import (
    checked_headers, correction_context, earlier_objections,
)
from adaptive_document_agent.services.llm.document_budget import LUNA, SOL, TERRA
from adaptive_document_agent.services.llm.sponsored import route


def test_literal_grid_preserves_unmarked_sibling_only_when_all_rows_are_on_page():
    cells = [["", "H1 2011", "H1 2012"], ["", "(Unaudited)", ""]]
    lines = ["H1 2011 H1 2012", "(Unaudited)"]
    table = SimpleNamespace(source_layout_status="checked", raw_header_cells=cells,
                            raw_header_spans=[], raw_header_lines=lines)
    page = SimpleNamespace(page_number=8, tables=[table], text="\n".join(lines))
    data = SimpleNamespace(document=SimpleNamespace(pages=[page]))
    assert checked_headers(data, {8}, character_limit=1024) == [dict(page=8, rows=cells, spans=[])]
    assert checked_headers(data, {8}, character_limit=10) == []
    assert checked_headers(data, {7}, character_limit=1024) == []
    page.text = lines[0]
    assert checked_headers(data, {8}, character_limit=1024) == []
    page.text = "\n".join(lines)
    table.raw_header_cells[1][2] = "(Audited)"
    assert checked_headers(data, {8}, character_limit=1024) == []


def test_correction_preserves_checked_feedback_but_sends_only_disputed_pages():
    prior = [dict(review=dict(verdicts=[
        dict(section_id="confirmed", accepted=False, reason="Check first issue."),
        dict(section_id="open", accepted=False, reason="Keep volume basis."),
        dict(section_id="open", accepted=True, reason="No issues."),
        dict(section_id="open", accepted=False, reason="Keep price basis."),
    ]))]
    only = {"open"}
    assert earlier_objections(prior, only, {"open": "Keep price basis."}) == {"open": ["Keep volume basis."]}
    checks = {"open": SimpleNamespace(pages=[4]), "confirmed": SimpleNamespace(pages=[9])}
    packets = {"one": dict(page=4, text="Open"), "two": dict(page=9, text="Confirmed")}
    context = dict(checks=[dict(section_id=k) for k in checks], header_positions=[dict(page=4),dict(page=9)],
                   complete_physical_pdf_pages=[4, 9], source_pages={k:v["text"] for k,v in packets.items()})
    filtered = correction_context(context, packets, only, checks)
    assert filtered["complete_physical_pdf_pages"] == [4]
    assert filtered["header_positions"] == [{"page": 4}]
    assert filtered["source_pages"] == {"one": "Open"}
    assert context["source_pages"] == {"one": "Open", "two": "Confirmed"}
    assert route("report", "AppendixDispositions") == LUNA
    assert route("report", "DisputedAppendixFindings") == SOL
    assert route("report", "SourceIntegrationReview") == TERRA
