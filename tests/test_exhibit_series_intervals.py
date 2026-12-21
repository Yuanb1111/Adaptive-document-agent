"""Verify reported lists and local explanations as independently located evidence."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_declarations import _matches
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_graph import branch
from tests.test_exhibit_plan import scoped, submit


DATES = "June 30, 2018, 2019 and 2020 and March 31, 2021"
AMOUNTS = "USD 1.0 million, USD 2.0 million, USD 3.0 million and USD 1.5 million"
LIST = f"As of {DATES}, we recorded project grants of {AMOUNTS}, respectively."
REVERSE = f"Our project grants totaled {AMOUNTS} as of {DATES}, respectively."
RISE = "The increase in our project grants from 2018 to 2020"
FALL = "The decrease in project grants as of March 31, 2021"


def case(sequence=LIST, rise=RISE, fall=FALL, *, second=False, inline=True, separator=" "):
    activity = "delayed approvals" if second else "local donations"
    opening = f"{sequence}{separator}{rise} was due to local donations."
    text = f"{opening}{separator}{fall} was due to delayed approvals."
    example = whole(text, "date")
    source, catalog, evidence, plan, copy = example
    rows = list(evidence.observations.values())[:3]
    rows.append(rows[-1].model_copy(update=dict(id="end", period="2021-03-31", period_end="2021-03-31",
                                                value=1500000, raw_value="1500")))
    evidence.observations.clear()
    evidence.observations.update({r.id: r for r in rows})
    evidence.result.observations = rows
    catalog["driver_periods"] = driver_periods(evidence.result, list(evidence.observations),
                                                evidence=evidence.endpoints["a"])
    driver, = plan["drivers"]
    left, right = (2, 3) if second else (0, 2)
    driver["scope"] = f"{rows[left].period} to {rows[right].period}"
    movement = driver["movement"]
    event = fall if second else f"{sequence}{separator}{rise}" if inline else rise
    movement.update(direction="decrease" if second else "increase", anchor=activity,
                    graph=dict(event=event, selected=1, branches=[
                        branch(1, 0, "contributes", "was due to", activity)]))
    copy["driver_1"].pop("reason")
    copy["driver_1"]["phrases"] = [dict(node=1, phrase=activity)]
    return example


@pytest.mark.parametrize("sequence", [LIST, REVERSE])
@pytest.mark.parametrize("second", [False, True])
@pytest.mark.parametrize("inline", [False, True])
def test_pair_full_disclosure_before_selecting_a_local_cause(sequence, second, inline):
    example = case(sequence, second=second, inline=inline)
    snapshot = deepcopy(example[3])
    sealed = resolved(example)
    series = sealed.series
    assert example[3] == snapshot
    assert series.source.text == sequence
    assert [v.raw for v in series.levels] == ["1000", "2000", "3000", "1500"]
    assert series.selected == sealed.levels
    assert [v.raw for v in sealed.levels] == (["3000", "1500"] if second else ["1000", "2000", "3000"])
    assert (series.first, series.last) == ((2, 3) if second else (0, 2))
    assert [v.text for v in series.qualifiers] == (["2020", "March 31, 2021"] if second else ["2018", "2020"])
    assert bool(series.preceding) == second
    for level in series.levels:
        for r in [level.source_name, level.source_period, level.source_amount, *series.qualifiers]:
            assert example[0].pages[r.page][r.start:r.end] == r.text


def test_qualified_interval_can_be_internal_to_the_sequence_but_cannot_omit_its_own_level():
    custom = case(rise=RISE.replace("2018", "2019"))
    with pytest.raises(ValueError):
        resolved(custom)
    driver = custom[3]["drivers"][0]
    driver["scope"] = "2019-06-30 to 2020-06-30"
    sealed = resolved(custom)
    assert (sealed.series.first, sealed.series.last) == (1, 2)
    assert len(sealed.levels) == 2 and len(sealed.series.levels) == 4
    wrong = case(sequence=LIST.replace(", 2019", "").replace(", USD 2.0 million", ""))
    with pytest.raises(ValueError):
        resolved(wrong)


def test_full_and_abbreviated_dates_retain_independent_witnesses_for_both_changes():
    explicit = RISE.replace("2018 to 2020", "June 30, 2018 to June 30, 2020")
    fall = FALL.replace("as of", "from June 30, 2020 to")
    first = resolved(case(rise=explicit, fall=fall))
    second = resolved(case(rise=explicit, fall=fall, second=True))
    assert first.series.levels == second.series.levels
    assert first.series.qualifiers[-1].text == second.series.qualifiers[0].text == "June 30, 2020"
    assert first.series.qualifiers[-1] != second.series.qualifiers[0]
    with pytest.raises(ValueError):
        resolved(case(rise=explicit.replace("June 30, 2020", "June 29, 2020")))


def test_a_short_year_with_two_possible_closes_is_never_decided_by_the_selected_rows():
    def two_closes(rise):
        example = case(sequence=LIST.replace("March 31, 2021", "September 30, 2020"), rise=rise)
        _, catalog, evidence, _, _ = example
        changed = evidence.observations["end"].model_copy(update=dict(
            period="2020-09-30", period_end="2020-09-30"))
        evidence.observations["end"] = changed
        evidence.result.observations = list(evidence.observations.values())
        catalog["driver_periods"] = driver_periods(evidence.result, list(evidence.observations),
                                                   evidence=evidence.endpoints["a"])
        return example

    with pytest.raises(ValueError, match="uniquely"):
        resolved(two_closes(RISE))
    qualified = resolved(two_closes(RISE.replace("2020", "June 30, 2020")))
    assert qualified.levels[-1].period == "2020-06-30"


@pytest.mark.parametrize("sequence", [
    REVERSE.replace("Our project", "Our regional project"),
    LIST + " " + LIST,
    LIST + " Program fees fell.",
    LIST.replace("USD 3.0 million and", "USD 3.0 million or"),
])
def test_parallel_lists_cannot_borrow_another_measure_or_hide_intervening_text(sequence):
    with pytest.raises(ValueError):
        resolved(case(sequence=sequence, inline=False))


@pytest.mark.parametrize("fault", ["exterior", "dimension", "link", "duplicate", "wrong_close"])
def test_entire_observation_path_stays_uniquely_bound(fault):
    example = case()
    data = example[2]
    row = data.observations["end"]
    if fault == "exterior":
        data.observations["end"] = row.model_copy(update=dict(value=1700000, raw_value="1700"))
    if fault == "dimension":
        data.observations["end"] = row.model_copy(update=dict(entity="Another entity"))
    if fault == "wrong_close":
        data.observations["end"] = row.model_copy(update=dict(period_end="2021-03-30"))
    if fault == "link":
        data.endpoints["a"]["2020-06-30 to 2021-03-31"] = []
    if fault == "duplicate":
        data.endpoints["a"]["2021-03-31"].append(("end",))
    with pytest.raises(ValueError):
        resolved(example)


@pytest.mark.parametrize("left,right", [
    ("June 30", "June 29"), ("2019", "2020"), ("2021", "2020"),
    ("USD 1.5", "USD 1.4"), ("USD 1.5", "EUR 1.5"), ("USD 2.0 million", "USD 2.0 billion"),
    ("USD 2.0 million, ", ""), ("USD 2.0", "USD 3.0"), ("respectively", "approximately"),
    ("recorded", "never recorded"), ("recorded project", "recorded regional project"),
    ("project grants", "project grants and scholarships"),
])
def test_a_broken_pair_anywhere_in_the_list_invalidates_its_slice(left, right):
    with pytest.raises(ValueError):
        resolved(case(sequence=LIST.replace(left, right)))


@pytest.mark.parametrize("rise", [
    RISE.replace("2020", "2019"), RISE.replace("2018", "2017"),
    RISE.replace("2018 to 2020", "2020 to 2018"), RISE.replace("to", "and"),
    RISE.replace("in our", "in their other"), RISE.replace("increase", "decrease"),
    RISE.replace(" from 2018 to 2020", ""), RISE.replace(" from 2018 to", " in"),
])
def test_end_date_cannot_create_a_baseline_without_an_adjacent_verified_boundary(rise):
    with pytest.raises(ValueError):
        resolved(case(rise=rise, second=True))


@pytest.mark.parametrize("scope", [
    "2018-06-30 to 2021-03-31", "2019-06-30 to 2021-03-31", "2018-06-30 to 2020-06-30",
])
def test_selected_scope_must_be_the_actual_local_interval(scope):
    wrong = case(second=True)
    wrong[3]["drivers"][0]["scope"] = scope
    with pytest.raises(ValueError):
        resolved(wrong)


@pytest.mark.parametrize("second", [False, True])
@pytest.mark.parametrize("fresh", [False, True])
def test_provenance_rechecked_after_composition_and_roundtrip(second, fresh):
    original = case(second=second, separator="\n")
    source, _, evidence, _, _ = original
    _, facts = submit(scoped(original) if fresh else original)
    fact, = facts.explanations
    proof = fact.change.attribution
    edge = proof.series
    assert edge == resolved(original).series
    record = json.loads(json.dumps(fact.record()))
    assert _matches(record, fact)
    stored = record["change"]["attribution"]["series"]
    assert len(stored["levels"]) == 4 and len(stored["qualifiers"]) == 2
    stored["levels"].pop()
    assert not _matches(record, fact)
    item = facts.drivers[0]
    pages = [NS(page_number=1, text=source.pages[1])]
    validate_published_change(item, facts.coordinates, evidence.observations, pages)
    for altered in (None, replace(edge, last=0), replace(edge, levels=edge.selected), replace(edge, qualifiers=())):
        changed = item.model_copy()
        changed._source_fact = replace(fact, change=replace(fact.change, attribution=replace(proof, series=altered)))
        with pytest.raises(ValueError):
            validate_published_change(changed, facts.coordinates, evidence.observations, pages)
    other = edge.levels[0 if second else -1]
    rows = dict(evidence.observations)
    rows[other.observation] = rows[other.observation].model_copy(update={"raw_value": "5555"})
    with pytest.raises(ValueError):
        validate_published_change(item, facts.coordinates, rows, pages)
