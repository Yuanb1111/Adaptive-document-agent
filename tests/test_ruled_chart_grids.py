"""Printed chart percentages belong to the axis or interval directly above them."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.review_source_notes import ReviewSourceNote, render_source_note
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.ruled_chart_grids import chart_grids
from adaptive_document_agent.extraction.source_geometry import GeometryLine, Glyph
from adaptive_document_agent.extraction.table_extractor import TableExtractor
from adaptive_document_agent.models.page import DocumentPage
from adaptive_document_agent.validation import ExtractionValidator


def _line(y, *words, size=6):
    return GeometryLine([Glyph(text, x-len(text)*1.5, y, x+len(text)*1.5, y+5, size)
                         for x, text in words], y, y+5, size)


def _panels(second="South", defect=None):
    lines, rules, content = [], [], []
    for y, area, first in [(0, "North", "14%"), (140, second, "21%")]:
        lines.extend([
            _line(y, (210, f"{area} demand by service"), size=10),
            _line(y+10, (210, "2021-2023E" if not y or defect != "title" else "2020-2023E"), size=10),
            _line(y+25, (35, "CAGR"), (80, "2021-2022"), (120, "2022-2023E"), (300, "115.2")),
            _line(y+35, (35, "Local"), (80, "7%"), (120, "12%"), (240, "90.4")),
            _line(y+45, (35, "Remote"), (80, "4%"), (120, "6%")),
        ])
        if y:
            content.extend(lines[-5:])
        lines.extend([
            _line(y+75, (180, "2021"), (240, "2022"), (300, "2023E")),
            _line(y+85, (85, "Local"), (180, first), (240, "15%"), (300, "22%")),
            _line(y+95, (85, "Remote"), (180, "-"), (240, "85%"), (300, "78%")),
        ])
        content.extend(lines[-3:])
        rules.extend([(20, y+82, 320), (20, y+92, 320)])
    if defect == "misaligned":
        lines[-1].words[-1].left -= 50
    elif defect == "legend":
        lines[-4].words[-1].right += 45
    elif defect == "unrelated":
        lines.append(_line(250, (20, "Unrelated"), (180, "34"), (240, "58")))
        content.append(lines[-1])
    return chart_grids((20, 70, 320, 300, content), lines, rules, 2, 420, 300, 0)


def _observations(panels):
    return [o for t in panels for o in ObservationExtractor()._table_observations(
        TableExtractor()._analytical_copy(t))]


def test_multiple_axes_and_adjacent_plot_numbers_remain_separate():
    tables = _panels()
    assert len({t.table_id for t in tables}) == 4
    assert tables[0].raw_header_cells == [["CAGR", "2021-2022", "2022-2023E"]]
    assert tables[0].raw_cells[0] == ["Local", "7%", "12%"]
    assert tables[1].raw_cells[1] == ["Remote", "-", "85%", "78%"]
    facts = _observations(tables)
    assert len(facts) == 18
    assert ExtractionValidator().validate(facts).valid
    assert {o.dimensions["table_context"] for o in facts} == {"North demand by service", "South demand by service"}
    assert [o.raw_value for o in facts if o.period == "2021"] == ["14%", "21%"]
    assert [(o.metric_original, o.period, o.raw_value) for o in facts[:2]] == [
        ("Local CAGR", "2021-2022", "7%"), ("Local CAGR", "2022-2023E", "12%")]
    assert facts[0].evidence[0].column_label == "CAGR 2021-2022"
    assert facts[0].evidence[0].extraction_method == "digital_chart_cell"


def test_chart_position_alone_cannot_distinguish_conflicting_values():
    report = ExtractionValidator().validate(_observations(_panels(second="North")))
    issue, = [i for i in report.issues if i.code == "conflicting_values"]
    assert {e.text for e in issue.evidence} == {"14%", "21%"}


@pytest.mark.parametrize("defect", ["title", "misaligned", "legend", "unrelated"])
def test_partial_geometry_cannot_replace_the_original_source_grid(defect):
    assert not _panels(defect=defect)


def _review_case():
    panels = _panels()
    tables = [TableExtractor()._analytical_copy(t) for t in panels]
    intros = ["The next chart shows participation in the north:", "This chart shows the southern area:"]
    sections = []
    for intro, legend, series in zip(intros, tables[::2], tables[1::2], strict=True):
        sections.extend([intro, series.table_title, *legend.raw_header_lines, *legend.raw_body_lines,
                         *series.raw_header_lines, *series.raw_body_lines])
    page = DocumentPage(page_number=2, text="\n\n".join(sections), tables=tables)
    result = SimpleNamespace(document=SimpleNamespace(pages=[page]), observations=_observations(panels))
    notes = [ReviewSourceNote(page=2, sentence=intro, cells=[
        dict(row_label="Local", period="2023E", raw_value="22%")]) for intro in intros]
    return result, page, notes


def test_reviewed_forecast_binds_to_one_caption_even_when_two_endpoints_are_identical():
    result, page, notes = _review_case()
    for table, note in zip(page.tables[1::2], notes, strict=True):
        text, ids = render_source_note(note, result, {2})
        assert text.endswith("Local (2023E): 22%.")
        assert len(ids) == 1
        assert {o.table_id for o in result.observations if o.id in ids} == {table.table_id}


@pytest.mark.parametrize("change", [
    "other_panel", "forecast_suffix", "missing_percent", "plot_label", "intervening_text",
    "single_intervening", "changed_grid", "duplicate_title", "context", "header", "same_cell",
])
def test_chart_note_requires_the_introduced_literal_grid(change):
    result, page, (note, _) = _review_case()
    table = page.tables[1]
    cell, = note.cells
    if change == "other_panel":
        cell.period, cell.raw_value = "2021", "21%"
    elif change == "forecast_suffix":
        cell.period = "2023"
    elif change == "missing_percent":
        cell.raw_value = "22"
    elif change == "plot_label":
        cell.raw_value = "115.2"
    elif change in {"intervening_text", "single_intervening"}:
        page.text = page.text.replace(table.table_title, "Another source\n\n" + table.table_title)
        if change == "single_intervening":
            page.tables = [table]
    elif change == "changed_grid":
        page.text = page.text.replace("14% 15%", "13% 15%")
    elif change == "duplicate_title":
        page.text += "\n\n" + table.table_title
    elif change == "context":
        table.context_label = "South demand by service"
    elif change == "header":
        table.raw_header_cells[0][1] = "2020"
    else:
        note.cells.append(cell)
    with pytest.raises(ValueError):
        render_source_note(note, result, {2})
