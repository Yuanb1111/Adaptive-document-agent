"""A named date tier or a closed movement schedule supplies literal scope."""
import pytest

from adaptive_document_agent.extraction.comparison_context import restore_comparison_context
from adaptive_document_agent.extraction.ruled_header_bands import scoped_caption
from adaptive_document_agent.extraction.ruled_source_tables import _grid
from tests.test_composite_source_evidence import conflicts, line, literal, read


def grid_lines(name="Site East"):
    return [
        line(10, (225, 250, "As at"), (325, 350, "As of")),
        line(20, (196, 250, "March 31,"), (296, 350, "29 February")),
        line(30, (30, 116, name), (230, 250, "2019"), (330, 350, "2020")),
        line(46, (30, 100, "Retention rate"), (230, 250, "18%"), (330, 350, "27%")),
        line(59, (30, 100, "Response rate"), (230, 250, "38%"), (330, 350, "41%")),
    ]


def test_years_alongside_a_corner_title_are_header_evidence():
    headers, rows, spans = _grid(grid_lines(), 30, 350, [(30, 40, 350)])
    assert len(headers) == 3 and not spans
    assert headers[-1] == ["Site East", "2019", "2020"]
    assert rows[0] == ["Retention rate", "18%", "27%"]
    grid = literal(headers, rows)
    values = read(grid)
    assert grid.column_periods == [None, "31 Mar 2019", "29 Feb 2020"]
    assert [v.raw_value for v in values] == ["18%", "27%", "38%", "41%"]
    assert all(v.unit == "percent" and v.dimensions["table_context"] == "Site East" for v in values)
    assert values[0].evidence[0].row_label == "Retention rate"
    assert values[0].evidence[0].page == grid.page
    other = literal([*headers[:-1], ["Site West", "2019", "2020"]],
                    [["Retention rate", "13%", "22%"]], page=13)
    assert not conflicts(values + read(other))
    other.raw_header_cells[-1][0] = "SITE   EAST"
    assert len(conflicts(values + read(other))) == 2


@pytest.mark.parametrize("fault", ["no_divider", "prior_unit", "prior_years", "unrelated_header"])
def test_year_like_amounts_do_not_become_dates_without_adjacent_date_evidence(fault):
    lines = grid_lines("Number of tickets")
    guides = [(30, 40, 350)]
    if fault == "no_divider":
        guides = []
    elif fault == "prior_unit":
        lines[1] = line(20, (230, 250, "Units"), (330, 350, "Units"))
    elif fault == "prior_years":
        lines[1] = line(20, (230, 250, "2017"), (330, 350, "2018"))
    else:
        lines[0] = line(10, (225, 250, "Initial"), (325, 350, "Final"))
    _, rows, _ = _grid(lines, 30, 350, guides)
    assert rows[0] == ["Number of tickets", "2019", "2020"]


@pytest.mark.parametrize("other_day", ["29 February", "31 April", "Unknown 1,", "", "1 Foo"])
def test_partial_or_invalid_dates_never_borrow_a_neighbours_month(other_day):
    table = literal([["", "As of", "As at"], ["", "September 10,", other_day],
                     ["", "2017", "2018"]], [["Visits", "89", "12"]])
    assert not read(table) and not any(table.column_periods)
    assert table.raw_cells == [["Visits", "89", "12"]]
    assert table.warnings


def test_a_split_date_and_an_independently_spanned_date_coexist():
    table = literal([["", "", "", "As of"], ["", "As at 31 March", "", "May 1,"],
                     ["", "2016", "2017", "2018"]], [["Requests", "89", "12", "3"]],
                    spans=[(1, 1, 2)])
    assert table.column_periods == [None, "31 Mar 2016", "31 Mar 2017", "1 May 2018"]
    assert [v.raw_value for v in read(table)] == ["89", "12", "3"]


def test_ordinary_source_prose_is_not_a_calendar_qualifier():
    from adaptive_document_agent.extraction.source_period_groups import corner_year_tier
    assert not corner_year_tier([["", "As of the report", "As at sign-off"]], ["Tickets", "2020", "2021"])


def movement(subject, page, added):
    table = literal([["", "FY2016", "FY2017"], ["", "Units", "Units"]],
                    [["Opening balance", "98", "104"], ["Additions", "6", added],
                     ["Closing balance", "104", str(104 + int(added))]], page=page)
    table.raw_context_lines = [subject]
    return table


def test_schedule_scope_is_literal_replayable_and_does_not_hide_real_disagreements():
    left = movement("Support tickets", 11, "30")
    right = movement("Hardware returns", 14, "5")
    observations = read(left) + read(right)
    assert not conflicts(observations)
    assert {i.dimensions["table_context"] for i in observations} == {"Support tickets", "Hardware returns"}
    unscoped = [v.model_copy(update={"dimensions": {}}) for v in observations]
    assert [v.dimensions["table_context"] for v in restore_comparison_context(unscoped, [left, right])] == [
        v.dimensions["table_context"] for v in observations]
    right.raw_context_lines = ["SUPPORT   tickets"]
    assert len(conflicts(read(left) + read(right))) == 2


@pytest.mark.parametrize("fault", ["preceding_row", "prose", "note", "mixed", "missing_close", "unproved"])
def test_arbitrary_text_above_the_grid_cannot_create_a_new_identity(fault):
    table = movement("Support tickets", 8, "14")
    if fault == "preceding_row":
        table.raw_context_lines = ["Requests 6,300 7,900"]
    elif fault == "prose":
        table.raw_context_lines = ["There were fewer requests."]
    elif fault == "note":
        table.raw_context_lines = ["Note on users"]
    elif fault == "mixed":
        table.raw_context_lines.append("Other description")
    elif fault == "missing_close":
        table.rows[-1].cells[0] = "Total"
    else:
        table.source_layout_status = "unavailable"
    assert read(table) and all("table_context" not in v.dimensions for v in read(table))


def test_wrapped_movement_caption_does_not_take_an_unrelated_sentence():
    text = ["More orders arrived. The following table shows changes in",
            "unfilled service requests as of the dates indicated."]
    caption = scoped_caption([line(10+i*10, (25, 330, s)) for i, s in enumerate(text)], 42)
    assert caption == "The following table shows changes in unfilled service requests as of the dates indicated."
    table = movement(caption, 5, "10")
    table.table_title = caption
    assert {v.dimensions["table_context"] for v in read(table)} == {"unfilled service requests"}


@pytest.mark.parametrize("heading", [
    "The following sets out a breakdown of balances of our {} as of the date shown:",
    "The table below shows a summary of the ageing analysis of our {} as of the date shown:",
    "{}",
])
def test_distinct_buckets_with_captions_do_not_merge(heading):
    observations = []
    for page, title in enumerate(["Received requests", "Fulfilled requests"], 3):
        text = heading.format(title)
        label = "Requests" if "breakdown" in text else "0 to 5 days"
        table = literal([["", "FY2014", "FY2015"]],
                        [[label, str(page), "83"], ["6–12 days", "22", "40"],
                         ["Over 12 days", "13", "41"]], page=page)
        caption = scoped_caption([line(16, (25, 310, text))], 42)
        if text.endswith(":"):
            assert caption == text
        table.raw_context_lines = [text]
        table.table_title = caption
        items = read(table)
        assert items and all(title in v.dimensions["table_context"] for v in items)
        observations.extend(items)
    assert not conflicts(observations)


def test_month_buckets_on_different_pages_keep_the_same_scope():
    observations = []
    for page in [4, 6]:
        table = literal([["", "FY2015", "FY2016"]], [["0 to 3 months", str(page), "4"],
                        ["4 to 5 months", "11", "20"], ["Over 5 months", "2", "3"]], page=page)
        table.raw_context_lines = ["New orders"]
        observations.extend(read(table))
    assert len(conflicts(observations)) == 1


def test_different_bucket_subtitles_prevent_false_page_continuations():
    from adaptive_document_agent.extraction.table_reconstructor import TableReconstructor
    tables = []
    for page, subject in enumerate(["Direct", "Indirect"], 3):
        table = literal([["", "FY2018", "FY2019"]], [["0 to 5 days", str(page), "3"],
                        ["Over 5 days", "24", "27"], ["", "39", "40"]], page=page)
        table.raw_context_lines = [subject]
        tables.append(table)
    joined = TableReconstructor().combine_continuations(tables)
    assert len(joined) == 2
    values = [v for t in joined for v in read(t)]
    assert {(v.source_page, v.dimensions["table_context"]) for v in values} == {(3, "Direct"), (4, "Indirect")}
    assert not conflicts(values)
