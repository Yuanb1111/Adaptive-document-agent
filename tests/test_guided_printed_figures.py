"""No network. Evidence shape and source coordinates decide whether a comparison is printable."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.figure_sources import author_options, catalog
from adaptive_document_agent.agent.guided.reading import Reading


def reading_for(*texts, positions=None, offset=0):
    pages = []
    for i, text in enumerate(texts):
        bullets = [s for s in text.splitlines() if s.strip().startswith("•")]
        blocks = [dict(text=s.lstrip(), bbox=[x, 45, 450, 80]) for s, x in zip(
            bullets, positions[i], strict=True)] if positions else []
        pages.append(SimpleNamespace(text=text, page_number=offset+i+1, text_blocks=blocks))
    return Reading(SimpleNamespace(pages=pages, outline=[]), [p.page_number for p in pages])


BUDGET = """The estimated programme budget is EUR240.0 million.
• Approximately EUR120.0 million (representing 50.0% of the budget) for infrastructure.
• Approximately EUR24.0 million (representing 10.0% of the budget) for equipment."""
REST = """• Approximately EUR96.0 million (representing 40.0% of the budget) for staff.
• Approximately EUR24.0 million (representing 10.0% of the budget) for reserves."""


def test_list_indent_must_follow_original_page_coordinates_even_when_both_subsets_sum_to_100():
    reading = reading_for(BUDGET, REST, positions=[[92, 118], [92, 92]], offset=6)
    c, = catalog(reading, "breakdown", {7, 8})
    assert c.pages == [7, 8] and c.total.amount == "240.0"
    assert c.items[-1].original.endswith("for reserves.")
    assert [x.rate for x in c.items] == ["50.0%", "40.0%", "10.0%"]
    assert all(x.marker_x == 92 and x.amount in x.source.text(reading) for x in c.items)
    assert not catalog(reading, "breakdown", {7})
    reading.unaligned.add(8)
    assert not catalog(reading, "breakdown", {7, 8})


SCHEDULE = """Reported total GBP80.0 thousand
• 60.0% of the budget, or GBP48.0 thousand for transport.
• 40.0% of the budget, or GBP32.0 thousand for venues."""


@pytest.mark.parametrize(("old", "new"), [
    ("40.0%", "41.0%"), ("GBP32", "USD32"), ("GBP32", "GBP31"), ("80.0", "81.0"),
    ("60.0%", "up to 60.0%"), ("80.0", "-80.0"), ("60.0%", "-60.0%"),
    ("GBP80.0 thousand", "an undisclosed amount"), ("GBP32.0 thousand", "GBP32.0 million"),
    ("40.0%", "50.0%"), ("venues.", "venues.\n• 2.0% of the budget, or GBP1.6 thousand more."),
])
def test_never_normalise_a_partial_wrong_or_ambiguous_distribution(old, new):
    data = reading_for(SCHEDULE.replace(old, new))
    assert not catalog(data, "breakdown", {1})


def test_apparent_complete_breakdown_followed_by_another_use_needs_its_own_basis():
    extra = "• 2.0% of the budget, or GBP1.6 thousand for printing."
    data = reading_for(SCHEDULE, extra, positions=[[46, 46], [46]])
    assert not catalog(data, "breakdown", {1, 2})
    nested = reading_for(SCHEDULE, extra, positions=[[46, 46], [68]])
    assert len(catalog(nested, "breakdown", {1, 2})) == 1


@pytest.mark.parametrize("spend, rate, indent, eligible", [
    ("32.0", "40.0", 65, True), ("31.0", "40.0", 65, False),
    ("32.0", "39.0", 65, False), ("32.0", "40.0", 85, False),
])
def test_detail_view_has_its_own_ordinal_and_must_reconcile_to_parent_and_whole(spend, rate, indent, eligible):
    nested = (f"• {rate}% of the budget, or GBP{spend} thousand for buses.\n"
              "• 20.0% of the budget, or GBP16.0 thousand for trains.\n")
    data = reading_for(SCHEDULE.replace("• 40.0%", nested+"• 40.0%"), positions=[[42, 65, indent, 42]])
    figure, = catalog(data, "breakdown", {1})
    assert len(figure.items) == 2
    assert bool(figure.children) == eligible
    if eligible:
        assert figure.catalog()["parent_row"] == 1
        assert [p.amount for p in figure.children] == ["32.0", "16.0"]
        assert all(p.amount in p.source.text(data) for p in figure.children)


def test_different_scale_percentage_first_and_positions_are_retained():
    data = reading_for(SCHEDULE)
    c, = catalog(data, "breakdown", {1})
    assert c.unit == "GBP thousand"
    assert [x.amount for x in c.items] == ["48.0", "32.0"]
    assert c.references == ["P1.1"]


def test_equal_numbers_can_suggest_a_more_detailed_original_but_cannot_copy_its_sources():
    from dataclasses import replace
    small, = catalog(reading_for(SCHEDULE), "breakdown", {1})
    detail = ("• 40.0% of the budget, or GBP32.0 thousand for buses.\n"
              "• 20.0% of the budget, or GBP16.0 thousand for trains.\n")
    lines = SCHEDULE.splitlines(keepends=True)
    text = "".join([*lines[:-1], detail, lines[-1]])
    full, = catalog(reading_for(text, positions=[[40, 65, 65, 40]], offset=4), "breakdown", {5})
    assert full.children
    alternate = replace(small, unit="USD thousand")
    partial, expanded, other = author_options([small, full, alternate])
    assert partial["same_numbers_with_detail"] == [full.identifier]
    assert partial["references"] == ["P1.1"] and "detail_rows" not in partial
    assert expanded["references"] == ["P5.1"] and len(expanded["detail_rows"]) == 2
    assert "same_numbers_with_detail" not in other
    assert "same_numbers_with_detail" not in author_options([small])[0]


RANK = """Passenger services in a region
CAGR          2018-2020 2020-2022E
Overall ticket sales   3.2%   41.4%
Eastern ticket sales   1.0%   41.4%
Western ticket sales   NA     22.5%
Central ticket sales   NA     NA
Unit USD million
2019 2020 2021E 2022E
Overall ticket sales    60.0  90.0  120.0 180.0
Western sales           43.0  30.0   40.0  45.0
Eastern sales           17.0  60.0   80.0 120.0
Central sales              -     -      -  15.0
"""


def test_rate_legend_uses_labels_not_position_and_preserves_dashes():
    r = reading_for(RANK, offset=8)
    c, = catalog(r, "ranking", {9})
    assert (c.interval, c.start, c.end, c.unit) == ("2020–2022E", "2020", "2022E", "USD million")
    assert c.items[0].rate == "22.5%" and c.items[0].amount == "45.0"
    assert c.items[0].rate_source.text(r).lstrip().startswith("Western ticket sales")
    assert (c.items[2].prior, c.items[2].rate) == ("-", "NA")
    assert c.total.amount == "180.0"


def test_separate_forecast_growth_window_is_retained_verbatim():
    r = reading_for("""Billion RMB
                 CAGR   CAGR
2022 2023 2024E 2025E 22-23 24E-25E
Road   1.0 2.0 3.0 3.3 100% 10.0%
Rail   5.0 6.0 7.0 8.4 20% 20.0%""")
    c, = catalog(r, "ranking", {1})
    assert (c.start, c.end, c.interval) == ("2023", "2025E", "2024E–2025E")


@pytest.mark.parametrize(("old", "new"), [
    ("Central sales", "Unknown sales"), ("15.0", "30.0"), ("2021E", "2019"),
    ("Central ticket sales", "Eastern ticket sales"), ("Unit USD million", ""),
    ("43.0  30.0", "43.0"), ("Unit USD million", "Unit USD million\nUnit EUR million"),
])
def test_incompatible_or_incomplete_rows_do_not_supply_a_ranking(old, new):
    assert not catalog(reading_for(RANK.replace(old, new)), "ranking", {1})
