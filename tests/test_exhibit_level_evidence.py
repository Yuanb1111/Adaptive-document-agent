"""Quantities have independent physical witnesses for every displayed period."""
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_plan import submit


SERIES = ("Dispatch duration decreased from 42 days in 2018 to 28 days in 2019, "
          "and further to 16 days in 2020, mainly due to local donations.")
SINGLE = ("Dispatch duration increased to 25 days in the first six months of 2020, "
          "mainly due to local donations.")


def measures(text=SERIES, *, unit="days", single=False, source="Dispatch duration"):
    case = whole(text)
    driver, = case[3]["drivers"]
    driver.update(subject="Dispatch duration", scope="6M2020" if single else "FY2018 to FY2020")
    driver["movement"].update(display_subject=driver["subject"], source_subject=source,
                              direction="increase" if single else "decrease")
    cells = case[2].observations
    for row, value in zip(list(cells.values()), (42, 28, 16, 22, 25), strict=True):
        closing = "-06-30" if row.period.startswith("6M") else "-12-31"
        cells[row.id] = row.model_copy(update=dict(metric_original=driver["subject"], unit=unit,
            currency=None, unit_scale=1, raw_value=str(value), raw_unit=None, value=value,
            period_end=row.period[-4:]+closing, table_id=None, row_id=None))
    return case


@pytest.mark.parametrize("unit,suffix", [("days", " days"), ("percent", "%"), ("multiple", " times")])
def test_intermediate_levels_preserve_period_value_and_unit_at_each_source_offset(unit, suffix):
    text = SERIES.replace(" days", suffix)
    case = measures(text, unit=unit)
    sealed = resolved(case)
    assert [p.period for p in sealed.levels] == ["FY2018", "FY2019", "FY2020"]
    for level in sealed.levels:
        value, when = level.source_amount, level.source_period
        assert text[value.start:value.end] == value.text == level.raw + suffix
        assert text[when.start:when.end] == when.text == level.period[-4:]
        assert value.end < when.start
    _, facts = submit(case)
    item, = facts.drivers
    pages = [NS(page_number=1, text=text)]
    cells = case[2].observations
    validate_published_change(item, facts.coordinates, cells, pages)
    middle = cells[sealed.levels[1].observation]
    cells[middle.id] = middle.model_copy(update={"value": 21})
    with pytest.raises(ValueError):
        validate_published_change(item, facts.coordinates, cells, pages)


@pytest.mark.parametrize("change", [
    "28 weeks", "28", "28 times", "28%", "27 days", "-28 days", "28.0 days",
    "28 days for fees", "28 days or 18 days", "USD 28 days",
])
def test_other_quantities_cannot_impersonate_the_middle_cell(change):
    with pytest.raises(ValueError):
        resolved(measures(SERIES.replace("28 days", change)))


def test_a_parallel_measure_cannot_lend_a_matching_level_to_the_series():
    changed = SERIES.replace("to 28 days", "and processing time fell to 28 days")
    with pytest.raises(ValueError):
        resolved(measures(changed))
    repeated = SERIES.replace("and further to", "and further decreased to")
    assert resolved(measures(repeated)).levels[-1].raw == "16"


@pytest.mark.parametrize("field,value", [
    ("unit_scale", 10), ("raw_value", "29"), ("raw_unit", "hours"), ("currency", "USD"),
    ("unit", "percent"), ("value", 21), ("period_end", "2019-05-31"),
])
def test_every_level_is_checked_against_its_own_cell(field, value):
    case = measures()
    rows = case[2].observations
    middle = next(r for r in rows.values() if r.period == "FY2019")
    rows[middle.id] = middle.model_copy(update={field: value})
    with pytest.raises(ValueError):
        resolved(case)


def test_single_level_has_one_physical_cell_and_no_invented_baseline():
    case = measures(SINGLE, single=True)
    bound = resolved(case)
    assert not bound.levels
    endpoint = bound.period.endpoint
    assert endpoint.source_period.text == "first six months of 2020"
    assert endpoint.source_amount.text == "25 days"
    assert SINGLE[endpoint.source_amount.start:endpoint.source_amount.end] == endpoint.source_amount.text
    assert (endpoint.raw, endpoint.value, endpoint.period) == ("25", 25, "6M2020")
    _, facts = submit(case, native=True)
    item, = facts.drivers
    cells = case[2].observations
    pages = [NS(page_number=1, text=SINGLE)]
    validate_published_change(item, facts.coordinates, cells, pages)
    cells[endpoint.observation] = cells[endpoint.observation].model_copy(update={"unit": "percent"})
    with pytest.raises(ValueError):
        validate_published_change(item, facts.coordinates, cells, pages)


@pytest.mark.parametrize("replacement", [
    "to 25", "to 25 hours", "to 25%", "to 29 days", "by 25 days", "to 25 days for another group",
    "to 25 days and 25 days", "and processing time increased to 25 days",
])
def test_single_level_cannot_claim_a_delta_or_a_different_quantity(replacement):
    with pytest.raises(ValueError):
        resolved(measures(SINGLE.replace("to 25 days", replacement), single=True))


def test_singular_and_plural_labels_still_need_a_literal_single_level():
    label = "Dispatch durations"
    text = SINGLE.replace("Dispatch duration", label)
    endpoint = resolved(measures(text, single=True, source=label)).period.endpoint
    assert endpoint.source_name.text == label
    assert endpoint.source_amount.text == "25 days"
    for changed in [text.replace("to 25 days ", ""), text.replace("25 days", "22 days")]:
        with pytest.raises(ValueError):
            resolved(measures(changed, single=True, source=label))


REVERSED = ("We had project grants of USD 3.0 million as of June 30, 2020, consisting of "
            "central support of USD 1.7 million and local grants of USD 1.3 million, "
            "which represented an increase of USD 2.0 million from our project grants of "
            "USD 1.0 million as of June 30, 2018. This increase was mainly due to local donations.")


def test_reversed_comparison_binds_the_delta_to_two_dated_totals_not_their_components():
    bound = resolved(whole(REVERSED, "date"))
    first, last = bound.levels
    assert (first.source_amount.text, last.source_amount.text) == ("USD 1.0 million", "USD 3.0 million")
    assert last.source_amount.end < bound.delta.start < bound.delta.end < first.source_amount.start
    assert bound.delta.text == "USD 2.0 million"


@pytest.mark.parametrize("nominal,wrong", [
    ("USD 3.0", "USD 1.7"), ("USD 2.0", "USD 1.3"), ("USD 1.0", "USD 1.3"),
    ("USD 2.0", "GBP 2.0"), ("2020", "2019"), ("2018", "2019"),
])
def test_reversed_comparison_must_still_match_its_displayed_path(nominal, wrong):
    with pytest.raises(ValueError):
        resolved(whole(REVERSED.replace(nominal, wrong), "date"))
