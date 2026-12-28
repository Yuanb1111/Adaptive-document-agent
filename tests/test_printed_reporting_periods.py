"""A year can occur twice under distinct printed durations or reporting scopes."""

import pytest

from adaptive_document_agent.extraction.borderless_layout import SourceLine
from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.period_header_geometry import geometric_periods
from adaptive_document_agent.extraction.reporting_scope import unit_qualified_title
from adaptive_document_agent.extraction.source_geometry import GeometryLine, Glyph
from adaptive_document_agent.extraction.source_period_groups import aligned_day_month_tier, qualified_source_periods
from adaptive_document_agent.validation import ExtractionValidator
from tests.test_source_header_scope_v141 import analytical, literal


def test_repeated_year_belongs_to_two_physical_duration_groups():
    headers = [SourceLine("Years ended Six months", [(0, 11, 75, 125), (12, 22, 175, 225)]),
               SourceLine("31 March ended 30 September", [(0, 8, 72, 128), (9, 27, 165, 235)])]
    tier = SourceLine("Note 2022 2023 2023 2024",
                      [(i, i+4, x-9, x+9) for i, x in zip((5, 10, 15, 20), (75, 125, 175, 225))])
    assert geometric_periods(headers, tier, 4) == ["FY2022", "FY2023", "6M2023", "6M2024"]
    years = tier.text.split()[1:]
    assert BorderlessTableExtractor._expand_periods(
        years, 4, [h.text for h in headers] + [tier.text], 2) == [None] * 4
    assert not geometric_periods(headers, SourceLine(tier.text), 4)


def test_spanned_duration_can_wrap_above_its_own_closing_date():
    source = literal([
        ["", "Years ended", "", "Three months", ""],
        ["", "30 June", "", "ended 31 March", ""],
        ["", "2022", "2023", "2023", "2024"],
        ["", "USD", "USD", "USD", "USD"],
        ["", "", "", "(Unaudited)", ""],
    ], [["Fees", "90", "120", "11", "15"], ["Purchases", "44", "97", "34", "25"]],
        spans=[(0, 1, 2), (0, 3, 4), (1, 1, 2), (1, 3, 4)])
    table = analytical(source)
    assert table.column_periods == [None, "FY2022", "FY2023", "3M2023", "3M2024"]
    assert table.column_audit_statuses[2:] == ["unknown", "unaudited", "unknown"]
    facts = ObservationExtractor()._table_observations(table)
    assert len(facts) == 8 and ExtractionValidator().validate(facts).valid
    source.raw_header_spans.pop()
    assert not any(analytical(source).column_periods)


@pytest.mark.parametrize("tail", ["31 March", "ended 31 April", "a different period", ""])
def test_malformed_or_unrelated_continuation_cannot_define_the_interim(tail):
    parsed, error = qualified_source_periods(
        [["", "Years ended", "Two months"], ["", "30 June", tail]], {1: "2023", 2: "2023"})
    assert not parsed and error


def _line(y, words):
    return GeometryLine([Glyph(text, x, y, x+len(text)*3, y+7, 8) for x, text in words], y, y+7, 8)


def test_complete_day_month_pairs_require_aligned_years_and_real_calendar_dates():
    top = _line(20, [(80, "31"), (89, "December"), (145, "29"), (154, "February")])
    bottom = _line(30, [(36, "Note"), (90, "2023"), (155, "2024")])
    row = ["", "Note", "2023", "2024"]
    days = aligned_day_month_tier(top, bottom, row)
    assert days == ["", "", "31 December", "29 February"]
    periods = {2: "2023", 3: "2024"}
    assert qualified_source_periods([days], periods) == ({2: "31 Dec 2023", 3: "29 Feb 2024"}, None)
    assert qualified_source_periods([["", "", "Years ended", "Years ended"], days],
                                    periods) == ({2: "FY2023", 3: "FY2024"}, None)
    bottom.words[-1].text = row[-1] = "2023"
    assert aligned_day_month_tier(top, bottom, row) is None
    bottom.words[-1].text = row[-1] = "2024"
    top.words[0].left -= 32
    assert aligned_day_month_tier(top, bottom, row) is None


def _scope(title, value, page):
    source = literal([[title, "", ""], ["(Expressed in US dollars)", "", ""],
                      ["", "31 March", "30 September"], ["", "2023", "2024"], ["", "USD", "USD"]],
                     [["Balance", value, "217"], ["Equipment", "10", "14"]],
                     page=page, lines=[title, "(Expressed in US dollars)", "31 March 30 September",
                                       "2023 2024", "USD USD"])
    return ObservationExtractor()._table_observations(analytical(source))


def test_printed_scope_is_preserved_and_an_unmarked_title_does_not_invent_an_entity():
    consolidated = _scope("Consolidated balances", "130", 3)
    other = _scope("Balances", "97", 4)
    assert len(consolidated) == len(other) == 4
    assert all(o.dimensions["reporting_basis"] == "Consolidated" for o in consolidated)
    assert all(not o.entity and "reporting_basis" not in o.dimensions for o in other)
    assert all(o.as_of_date in {"2023-03-31", "2024-09-30"} for o in other + consolidated)
    assert ExtractionValidator().validate(consolidated + other).valid
    conflict = _scope("Consolidated balances", "136", 5)
    assert not ExtractionValidator().validate(consolidated + other + conflict).valid


@pytest.mark.parametrize("title", ["Information about consolidated balances",
                                    "Group and Company", "Consolidated balances."])
def test_incidental_entity_mentions_do_not_qualify_a_table(title):
    assert unit_qualified_title([title, "(Expressed in dollars)", "2021 2022"]) is None
