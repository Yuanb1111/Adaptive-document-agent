"""Scope is recovered from source occurrences, independently of PDF line wrapping."""
import pytest

from adaptive_document_agent.services.summary_value_spans import occurrences, projected


def check_locations(text):
    points = list(occurrences(text))
    for p in points:
        assert text[p.start:p.end] == p.raw
        assert p.forecast == bool(p.forecast_span)
        if p.forecast_span:
            start, end = p.forecast_span
            assert projected(text[start:end])
            assert p.sentence_start <= start < end <= p.sentence_end
        if p.period_span:
            start, end = p.period_span
            assert p.sentence_start <= start < end <= p.sentence_end
            assert text[start:end] == p.period_text
        else:
            assert not p.periods and not p.period_text
    return points


@pytest.mark.parametrize("opening", [
    "In 2016, annual exports were EUR7 million",
    "Annual exports were EUR7 million in 2016",
])
@pytest.mark.parametrize("detail", [
    "corresponding to a growth rate of", "with a growth rate of", "a stated annual increase of",
])
def test_role_and_date_range_survive_wraps_at_every_space(opening, detail):
    sentence = (opening + " and are expected to reach EUR17 million by 2032, " +
                detail + " 8% from 2016 to 2032.")
    for i, char in enumerate(sentence):
        if char != " ":
            continue
        source = sentence[:i] + "\n  " + sentence[i+1:]
        first, last, change = check_locations(source)
        assert [p.periods for p in (first, last, change)] == [("2016",), ("2032",), ("2016", "2032")]
        assert not first.forecast and not last.forecast_inherited
        assert change.forecast_inherited and change.forecast_span == last.forecast_span
        assert source[slice(*change.forecast_span)] == "expected"
        assert not any(p.forecast_conflict for p in (first, last, change))


@pytest.mark.parametrize("tail", [
    " with growth of 8% from 2016 to 2020.",
    " while recorded growth was 8% from 2016 to 2032.",
    " but historical growth was 8% from 2016 to 2032.",
    " and reported growth of 8% from 2016 to 2032.",
    "; growth of 8% from 2016 to 2032.",
    ". Growth of 8% from 2016 to 2032.",
    " with growth of 8% from 2032 to 2040.",
])
def test_a_shared_year_alone_does_not_transfer_a_forecast(tail):
    first, second = check_locations("Expenses are forecast to reach EUR9 million by 2032" + tail)
    assert first.forecast and not second.forecast


@pytest.mark.parametrize("cue", ["not projected", "never forecast", "not expected", "not currently estimated"])
def test_a_negated_qualification_cannot_become_reported_by_dropping_the_cue(cue):
    amount, change = check_locations(
        f"Expenses are {cue} to reach EUR9 million by 2032, with growth of 8% from 2016 to 2032.")
    assert amount.forecast_conflict and change.forecast_conflict
    assert not projected(cue)


@pytest.mark.parametrize("years", ["in 2020 and 2022", "in 2020, 2022 respectively"])
def test_ordered_periods_attach_to_distinct_positions_even_with_equal_values(years):
    a, b = check_locations(f"Participation is projected to be 20% and 20% {years}.")
    assert a.forecast_span == b.forecast_span and b.forecast_inherited
    assert a.periods == ("2020",) and b.periods == ("2022",)
    assert a.period_span != b.period_span and a.start != b.start


def test_a_shared_interval_does_not_turn_into_distinct_endpoints():
    a, b = check_locations("Growth rates were 14% and 16% from 2019 to 2021.")
    assert a.periods == b.periods == ("2019", "2021")
    assert a.period_span == b.period_span and not a.forecast and not b.forecast


def test_an_independent_statement_cannot_supply_the_missing_period():
    a, b = check_locations("Participation was 20% while retention was 30% in 2021.")
    assert not a.periods and b.periods == ("2021",)


def test_an_interim_and_annual_period_keep_their_duration_in_wrapped_text():
    a, b = check_locations("Annual sales were EUR12 million in FY2025 and EUR4 million "
                            "for the four\nmonths ended April 30,\n2025.")
    assert a.periods == ("FY2025",) and b.periods == ("4M2025",)
    assert b.period_text == "four\nmonths ended April 30,\n2025"


@pytest.mark.parametrize("first,periods", [("", ()), (" in March 2020", ("2020",))])
def test_an_independent_leading_period_stays_with_its_own_operand(first, periods):
    a, b = check_locations(
        f"Participation was 20%{first}, while in 2021 retention was 30%.")
    assert a.periods == periods and b.periods == ("2021",)


@pytest.mark.parametrize("end,shared", [
    ("December 31, 2031", True), ("December 30, 2031", False), ("November 30, 2031", False),
    ("2031", False),
])
def test_transfer_requires_the_same_complete_calendar_endpoint(end, shared):
    a, b = check_locations(
        "Participation is forecast to reach 40% by December 31,\n2031, "
        f"with growth of 3% from November 30, 2022 to {end}.")
    assert a.forecast and b.forecast is shared
    assert a.period_text == "December 31,\n2031"
    assert b.period_text == "November 30, 2022 to " + end


@pytest.mark.parametrize("separator", [" ", "\n", "\n\n"])
def test_layout_without_a_list_or_matching_period_cannot_propagate_role(separator):
    a, b = check_locations(f"Estimated participation 40%{separator}25%")
    assert a.forecast and not b.forecast
