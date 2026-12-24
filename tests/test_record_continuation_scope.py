"""Reading-order, reporting scope and literal record identity at page breaks."""
import pytest

from adaptive_document_agent.document_model.series import conflicting_groups
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.record_table_headers import reporting_period_row
from adaptive_document_agent.extraction.source_axes import row_axes
from adaptive_document_agent.extraction.table_reconstructor import TableReconstructor
from adaptive_document_agent.models.table import ExtractedTable, TableRow


def block(page, name, *, top=40, period=None, area="North wing", count="18"):
    tiers = [["Site", "Output", "Share", "Area"], ["", "", "(%)", ""]]
    cells = ["Depot", count, "1.2", area]
    return ExtractedTable(
        table_id=name, page=page, headers=["Site", "Output", "Share (%)", "Area"],
        column_types=["label", "amount", "percentage", "amount"],
        column_periods=[None, period, period, None],
        rows=[TableRow(page=page, cells=cells)], raw_cells=[cells],
        raw_cells_include_headers=False, raw_header_cells=tiers,
        raw_header_lines=["Site Output Share Area", "(%)"],
        source_layout_status="checked", reading_bbox=(50, top, 450, top + 100),
        confidence=.9,
    )


def combine(*tables):
    return TableReconstructor().combine_continuations(list(tables))


def test_page_breaks_are_physical_and_a_new_heading_on_the_same_page_starts_a_new_series():
    first = block(10, "j", period="4M2030")
    first.raw_header_lines.insert(0, "Four months ended April 30, 2030")
    older = block(12, "a", top=360, period="FY2029")
    # Deliberately reverse the hash order and the input order of the two blocks.
    tables = combine(older, block(13, "end"), block(12, "z"), first, block(11, "next"))
    assert [(t.table_id, [r.page for r in t.rows]) for t in tables] == [
        ("j", [10, 11, 12]), ("a", [12, 13])]
    assert [t.column_periods[1] for t in tables] == ["4M2030", "FY2029"]
    assert [r.page for r in first.rows] == [10]
    assert all(r.page == 12 for r in older.rows)


@pytest.mark.parametrize("date, expected", [
    ("Eight months ended August 31, 2031", "8M2031"),
    ("Two months ended 28 February 2021", "2M2021"),
    ("One month ended March 31, 2024", "1M2024"),
    ("Sixteen months ended December 31, 2028", None),
    ("Project began four months ended April 30, 2030", None),
    ("For the four months ended April 30, 2030 and earlier periods", None),
])
def test_whole_date_headings_only(date, expected):
    assert reporting_period_row([date]) == expected


def test_undated_parent_cannot_absorb_an_explicit_reporting_scope():
    assert len(combine(block(1, "a"), block(2, "b", period="FY2030"))) == 2


@pytest.mark.parametrize("field, a, b", [
    ("column_periods", [None, "FY2030", None, None], [None, None, "FY2030", None]),
    ("column_scales", [None, 1, 1, None], [None, 1000, 1, None]),
    ("column_currencies", [None, "GBP", None, None], [None, "EUR", None, None]),
    ("column_types", ["label", "amount", "percentage", "amount"],
                     ["label", "days", "percentage", "amount"]),
])
def test_conflicting_column_scope_stops_a_chain(field, a, b):
    left, middle, right = block(3, "a"), block(4, "b"), block(5, "c")
    setattr(left, field, a)
    setattr(right, field, b)
    assert [t.table_id for t in combine(left, middle, right)] == ["a", "c"]


def test_same_page_is_never_a_continuation_even_when_all_headings_match():
    early, late = block(5, "z"), block(5, "a", top=240)
    before = block(4, "x")
    assert [(t.table_id, len(t.rows)) for t in combine(late, before, early)] == [
        ("x", 2), ("a", 1)]


def test_unpositioned_tables_preserve_source_order():
    early, late = block(5, "z"), block(5, "a", top=240)
    early.reading_bbox = None
    assert [t.table_id for t in combine(early, late)] == ["z", "a"]


def test_distinct_named_text_fields_preserve_both_rows_and_their_source_pages():
    table, = combine(block(1, "a"), block(2, "b", area="South wing", count="35"))
    assert row_axes(table) == {0: {"Area": "North wing"}, 1: {"Area": "South wing"}}
    obs = ObservationExtractor()._table_observations(table)
    assert not conflicting_groups(obs)
    assert [(o.raw_value, o.category_dimensions["Area"], o.evidence[0].page)
            for o in obs if o.raw_value != "1.2"] == [
        ("18", "North wing", 1), ("35", "South wing", 2)]
    assert not row_axes(block(1, "normal"))


@pytest.mark.parametrize("text", ["North wing", "NORTH  wing", "", None, "See above.",
                                   "N/A", "12.7", "—", "Ditto", "USD"])
def test_duplicate_values_without_distinct_record_fields_remain_conflicts(text):
    table, = combine(block(1, "a"), block(2, "b", area=text, count="35"))
    assert not row_axes(table)
    assert conflicting_groups(ObservationExtractor()._table_observations(table))


@pytest.mark.parametrize("reason", ["unchecked", "unit", "unnamed", "ambiguous", "ref"])
def test_incomplete_field_proof_cannot_resolve_a_duplicate(reason):
    table, = combine(block(1, "a"), block(2, "b", area="South wing", count="35"))
    if reason == "unchecked":
        table.source_layout_status = "unchecked"
    elif reason == "unit":
        table.raw_header_cells[1][3] = "(%)"
    elif reason == "unnamed":
        table.raw_header_cells[0][3] = ""
    elif reason == "ref":
        table.raw_header_cells[0][3] = table.headers[3] = "Notes"
    else:
        table.rows[1].alignment_status = "ambiguous"
    assert not row_axes(table)


def test_three_rows_with_a_repeated_record_still_report_the_actual_conflict():
    table, = combine(block(1, "a"), block(2, "b", area="West wing", count="23"),
                     block(3, "c", count="27"))
    conflicts = conflicting_groups(ObservationExtractor()._table_observations(table))
    assert [[o.raw_value for o in group] for group in conflicts] == [["18", "27"]]
