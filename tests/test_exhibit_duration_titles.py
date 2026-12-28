"""A printed duration category does not authorize its numbers in any other claim."""
import pytest

from adaptive_document_agent.agent.exhibit_subject import duration_row_title, title_view
from adaptive_document_agent.agent.retained_page_sources import RetainedPage, page_bindings
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.source_table_audit import table_digest
from adaptive_document_agent.extraction.table_extractor import TableExtractor
from adaptive_document_agent.models import DocumentPage, ExtractedTable
from tests.test_exhibit_numbered_subject import case


@pytest.mark.parametrize("label", ["3 to 9 weeks", "Over 9 days", "2至4年", "8–14 hours"])
def test_duration_is_authorized_only_as_the_complete_heading(label):
    c = case(label, wrap=False)
    page = RetainedPage(title=label, message="Confirm ongoing eligibility.")
    args = c.insight, c.primary, c.context, c.result
    assert page_bindings(page, *args)[:2] == (label, page.message)
    for field, value in [("title", label + " 921"), ("message", "Delivery takes " + label + ".")]:
        with pytest.raises(ValueError, match="outside its bound evidence"):
            page_bindings(page.model_copy(update={field: value}), *args)
    assert title_view(label + " 9", None, duration_title=label) == label + " 9"


@pytest.mark.parametrize("change", [
    None, "inventory", "literal", "header", "amount", "row", "column", "page", "duplicate", "other_table",
])
def test_duration_requires_a_unique_audited_row_and_the_same_cells(change):
    label = "3 to 9 weeks"
    raw = ExtractedTable(table_id="record", page=3, source_layout_status="checked",
        raw_header_cells=[["", "2022", "2023"], ["", "USD", "USD"]],
        raw_header_lines=["2022 2023", "USD USD"],
        raw_cells=[[label, "153", "249"], ["Over 9 weeks", "105", "135"]],
        raw_body_lines=[label + " 153 249", "Over 9 weeks 105 135"])
    table = TableExtractor()._analytical_copy(raw)
    page = DocumentPage(page_number=3, raw_tables=[raw], tables=[table],
        text="\n".join(raw.raw_header_lines + raw.raw_body_lines),
        source_table_inventory=dict(status="checked", method="independent_decoded_ruling_geometry",
            table_ids=[raw.table_id], region_count=1, table_digests={raw.table_id: table_digest(raw)}))
    rows = {o.id: o for o in ObservationExtractor()._table_observations(table)}
    primary = [key for key, o in rows.items() if o.metric_original == label]
    assert len(primary) == 2
    row = rows[primary[-1]]
    if change == "inventory":
        page.source_table_inventory.clear()
    elif change == "literal":
        raw.raw_cells[0][1] = "152"
    elif change == "header":
        table.column_periods[1] = "2021"
    elif change == "amount":
        row.raw_value = "248"
    elif change == "row":
        row.row_id = 1
    elif change == "column":
        row.column_id = 1
    elif change == "page":
        row.evidence[0].page = 5
    elif change == "duplicate":
        page.text += "\n" + raw.raw_body_lines[0]
    elif change == "other_table":
        row.table_id = row.evidence[0].table_id = "unrelated"
    assert duration_row_title(label, primary, rows, [page]) == (None if change else label)
    assert not duration_row_title("Over 9 weeks", primary, rows, [page])
    assert not duration_row_title(label, [], rows, [page])
