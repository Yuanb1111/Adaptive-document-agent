"""Independent periods, measures and explicitly titled groups on narrow source grids."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.extraction.borderless_header_bands import (
    calendar_row, captioned_fields, dated_column_groups, dated_measure_units, ruled_field_labels,
)
from adaptive_document_agent.extraction.borderless_layout import SourceLine
from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.period_header_geometry import geometric_periods
from adaptive_document_agent.validation import ExtractionValidator
from tests.test_source_header_scope_v141 import analytical, literal


def _line(y, *entries):
    spans, text = [], ""
    for x, word in entries:
        text += " " if text else ""
        spans.append((len(text), len(text) + len(word), x, x+len(word)*3))
        text += word
    return SourceLine(text, spans, y, y+8)


def _page(*rows):
    return SimpleNamespace(edges=[dict(orientation="h", x0=a, x1=b, top=y+9)
                                  for y, bands in rows for a, b in bands])


def _grouped():
    page = _page((10, [(100, 210), (220, 270), (280, 330)]),
                 (34, [(100, 150), (160, 210), (220, 270), (280, 330)]))
    lines = [_line(0, (225, "New"), (285, "East")),
             _line(10, (140, "West"), (225, "Town"), (285, "Harbor")),
             _line(22, (104, "30 June"), (163, "31 December"), (223, "31 December"), (283, "31 December")),
             _line(34, (110, "2023"), (170, "2023"), (230, "2023"), (290, "2023"))]
    return lines, page


def test_separate_entity_heading_can_cover_two_distinct_dates():
    lines, page = _grouped()
    periods, groups, raw = dated_column_groups(lines, 3, 4, page)
    assert periods == ["30 Jun 2023", "31 Dec 2023", "31 Dec 2023", "31 Dec 2023"]
    assert groups == {1: "West", 2: "West", 3: "New Town", 4: "East Harbor"}
    assert raw == [line.text for line in lines]
    table = analytical(literal([["", *periods]], [["Balance", "100", "200", "310", "410"]]))
    table.positioned_column_groups = groups
    table.column_periods = [None, *periods]
    facts = ObservationExtractor()._table_observations(table)
    assert [o.dimensions["column_group"] for o in facts] == list(groups.values())
    assert ExtractionValidator().validate(facts).valid
    # A second physical column is not itself an independent reporting scope.
    table.positioned_column_groups[4] = "New Town"
    assert not ExtractionValidator().validate(ObservationExtractor()._table_observations(table)).valid


@pytest.mark.parametrize("defect", ["absent", "overlap", "crossed", "invalid", "partial", "duplicate"])
def test_uncertain_column_group_geometry_stays_unassigned(defect):
    lines, page = _grouped()
    if defect == "absent":
        page.edges.pop()
    elif defect == "overlap":
        page.edges[1]["x0"] -= 15
    elif defect == "crossed":
        page.edges[0]["x1"] -= 10
    elif defect == "invalid":
        lines[2].text = lines[2].text.replace("30 June", "31 June")
    elif defect == "partial":
        lines[1].spans.pop()
    else:
        lines[3].spans[0] = (0, 4, 167, 180)
    assert dated_column_groups(lines, 3, 4, page) is None


def test_multiline_fields_require_both_a_printed_unit_tier_and_matching_column_edges():
    page = _page((10, [(100, 160), (170, 230), (240, 300)]))
    lines = [_line(0, (110, "Service"), (182, "Other")),
             _line(10, (110, "fees"), (182, "income"), (250, "Total")),
             _line(22, (110, "USD'000"), (182, "USD'000"), (250, "USD'000"))]
    anchors = ([160, 230, 300], [145, 215, 285], 70)
    names, raw = ruled_field_labels(lines, 3, 3, page, anchors)
    assert names == ["Service fees", "Other income", "Total"]
    assert raw == [s.text for s in lines]
    anchors[0][0] -= 12
    assert ruled_field_labels(lines, 3, 3, page, anchors) is None


def test_explicit_dated_introduction_and_currency_prefixed_amount():
    lines = [_line(0, (10, "The table shows interests on March 5, 2024:")),
             _line(10, (10, "Holder"), (110, "Capital"), (185, "Share %"))]
    page = _page((10, [(5, 80), (105, 172), (182, 235)]))
    group = [SimpleNamespace(line_index=2, boxes=((107, 153), (188, 205)))]
    names, groups, source, date = captioned_fields(lines, group, 2, page)
    assert (names, groups, date) == (["Capital", "Share %"], {}, "5 Mar 2024")
    assert source == [s.text for s in lines]
    row = BorderlessTableExtractor._parse_row(2, "Project A .... RMB12,305,998 10.12%")
    assert row.label == "Project A" and row.values == ["RMB12,305,998", "10.12%"]
    group[0].boxes = ((101, 181), (188, 205))
    assert captioned_fields(lines, group, 2, page) is None


def test_shared_scenario_columns_keep_their_own_repeated_fields():
    lines = [_line(0, (10, "Based on a rate of 4%")),
             _line(12, (111, "Scenario"), (230, "Scenario")),
             _line(22, (111, "with fees"), (230, "without fees")),
             _line(34, (20, "Region"), (105, "Sales"), (163, "Volume"), (223, "Sales"), (283, "Volume"))]
    page = _page((22, [(100, 210), (220, 330)]),
                 (34, [(15, 80), (100, 150), (160, 210), (220, 270), (280, 330)]))
    group = [SimpleNamespace(line_index=4, boxes=((107, 125), (165, 192), (228, 252), (305, 330)))]
    names, owners, source, date = captioned_fields(lines, group, 4, page)
    assert names == ["Sales", "Volume", "Sales", "Volume"]
    assert owners == {1: "Scenario with fees", 2: "Scenario with fees",
                      3: "Scenario without fees", 4: "Scenario without fees"}
    assert date is None and source == [s.text for s in lines]
    page.edges[0]["x1"] -= 8
    assert captioned_fields(lines, group, 4, page) is None


def test_two_bases_at_the_same_date_do_not_form_a_breakdown():
    table = analytical(literal([["The Group", ""], ["", "USD"]],
        [["Held", ""], ["At 30 April 2024", "12"], ["Issued", ""],
         ["At 31 March 2024", "2"], ["At 30 April 2024", "5"]], lines=["The Group", "USD"]))
    facts = ObservationExtractor()._table_observations(table)
    assert [o.parent_section for o in facts] == ["Held", "Issued", "Issued"]
    assert all(o.entity == "The Group" for o in facts)
    assert ExtractionValidator().validate(facts).valid


def test_complete_calendar_rows_and_close_duration_headings():
    assert calendar_row("31 May 2024 30 November 2024") == ["31 May 2024", "30 Nov 2024"]
    assert not calendar_row("31 May 2024 31 November 2024")
    assert not calendar_row("paid on 31 May 2024 and 30 November 2024")
    # Centers of the two printed phrases are 145 and 217. Each sits
    # directly between the centers of its two year columns.
    tier = _line(0, (115, "Years ended 31 March"), (181, "Six months ended 30 June"))
    years = _line(11, (121, "2022"), (157, "2023"), (193, "2023"), (229, "2024"))
    assert geometric_periods([tier], years, 4) == ["FY2022", "FY2023", "6M2023", "6M2024"]


def test_range_amounts_are_labels_and_the_reported_numbers_are_counts():
    rows = []
    for text in ["Nil to HK$ 1,000 4 5", "HK$ 1,001 to HK$ 2,000 7 2"]:
        parsed = BorderlessTableExtractor._parse_row(1, text)
        rows.append([parsed.label, *parsed.values])
    assert rows[1] == ["HK$ 1,001 to HK$ 2,000", "7", "2"]
    table = analytical(literal([["", "2023", "2024"]], rows))
    table.headers = ["label", "Number of people", "Number of people"]
    table.column_types = ["label", "count", "count"]
    facts = ObservationExtractor()._table_observations(table)
    assert [o.value for o in facts] == [4, 5, 7, 2]
    assert all(o.unit == "count" and not o.currency and o.raw_unit == "Number of people" for o in facts)


def test_parenthesized_scale_is_not_a_value_and_explicit_counts_keep_their_scale():
    parsed = BorderlessTableExtractor._parse_row(1, "Fees (in USD'000) (451) 562")
    assert parsed.label == "Fees (in USD'000)" and parsed.values == ["(451)", "562"]
    table = analytical(literal([["", "2023", "2024"]],
        [["Number of shares (in thousands)", "619", "824"]]))
    facts = ObservationExtractor()._table_observations(table)
    assert [(o.value, o.raw_value) for o in facts] == [(619000, "619"), (824000, "824")]


def test_currency_and_adjacent_count_scale_have_independent_physical_columns():
    page = _page((62, [(100, 240), (250, 390)]),
                 (74, [(100, 165), (175, 240), (250, 315), (325, 390)]))
    lines = [_line(0, (10, "Prior text.")), _line(20, (10, "(b) City program")),
             _line(40, (10, "These measurements are as follows:")),
             _line(62, (120, "31 March 2023"), (270, "31 March 2024")),
             _line(74, (110, "Price"), (177, "Number of units"), (260, "Price"), (327, "Number of units")),
             _line(86, (112, "USD"), (180, "'000"), (258, "USD"), (331, "'000"))]
    names = ["Price", "Number of units"]*2
    periods = ["31 Mar 2023"]*2 + ["31 Mar 2024"]*2
    units, label = dated_measure_units(lines, 3, 6, page, names, periods)
    assert units == {1: "USD", 2: "'000", 3: "USD", 4: "'000"}
    assert label == "(b) City program"
    tbl = analytical(literal([["", "2023", "2023", "2024", "2024"]],
                             [["Issued", "19.95", "130", "14.41", "57"]]))
    tbl.headers = ["label", *names]
    tbl.raw_header_lines = [s.text for s in lines[3:]]
    tbl.column_types = ["label", "amount", "count", "amount", "count"]
    tbl.positioned_column_units = units
    facts = ObservationExtractor()._table_observations(tbl)
    assert [(o.value, o.currency) for o in facts] == [
        (19.95, "USD"), (130000, None), (14.41, "USD"), (57000, None)]
    page.edges.pop()
    assert dated_measure_units(lines, 3, 6, page, names, periods) is None
