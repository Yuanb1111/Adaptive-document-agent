"""Original sentence boundaries, measured continuations and explanations of reported levels."""
from copy import deepcopy
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_periods import mentions
from adaptive_document_agent.services.claim_facts import Reference
from tests.test_exhibit_causality import resolved
from tests.test_exhibit_cross_sentence import CHANGE, OFFSET, RESUMED, continuation
from tests.test_exhibit_graph import graph
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_measured_event import LABEL, disclosure
from tests.test_exhibit_plan import submit


def split_link(event=CHANGE, link=RESUMED, **kwargs):
    case = continuation(event, link, OFFSET, **kwargs)
    graph(case)["event"] = CHANGE[:-1]
    graph(case)["branches"][0]["link"] = "primarily due to"
    return case


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("short", [True, False])
def test_source_opening_and_terminal_are_verified_without_rewriting_the_event(native, short):
    case = split_link()
    if not short:
        graph(case)["branches"][0]["link"] = RESUMED
    before = deepcopy(case[3])
    page, facts = submit(case, native=native)
    assert page.authorship.plan.model_dump() == before == case[3]
    event = facts.explanations[0].change
    assert event.source_comparison.text == CHANGE[:-1]
    assert event.attribution.connector.text == graph(case)["branches"][0]["link"]
    assert [b.role for b in event.attribution.graph.branches] == ["contributes", "offsets"]
    assert event.attribution.excerpt.text == case[0].pages[1]


@pytest.mark.parametrize("kw", [
    dict(event=CHANGE[:-1] + ", except for refunds."),
    dict(event="Previously, " + CHANGE), dict(event=CHANGE[:-1] + " while applications fell."),
    dict(link="This decrease was primarily due to"), dict(link="This increase was not primarily due to"),
    dict(link="This increase in costs was primarily due to"),
    dict(link="This increase might have been primarily due to"),
    dict(between="Another item changed. "), dict(between="\n\n"), dict(before_offset="\n\n"),
])
def test_an_unbound_qualifier_cannot_be_treated_as_punctuation(kw):
    with pytest.raises(ValueError):
        resolved(split_link(**kw))


@pytest.mark.parametrize("edit", ["omit", "reason", "role", "link", "event"])
def test_short_locator_retains_all_attribution_and_counterweight_checks(edit):
    case = split_link()
    g = graph(case)
    branches = g["branches"]
    if edit == "omit":
        branches.pop()
    elif edit == "event":
        g["event"] = g["event"][:-1]
    elif edit == "reason":
        branches[0]["reason"] = "donations"
    elif edit == "role":
        branches[-1]["role"] = "contributes"
    else:
        branches[-1]["link"] = "offset by"
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("gap", [" ", "  ", "\t", "\n", " \r\n  ", "\u00a0"])
def test_wrapped_year_keeps_physical_positions(gap):
    text = "Lead time fell from 18 days in 2017 to 16 days in" + gap + "2018"
    periods = mentions(Reference(3, 17, 17+len(text), text))
    assert [v.label for v in periods] == ["FY2017", "FY2018"]
    for period in periods:
        p = period.source
        assert p.text == text[p.start-17:p.end-17] == period.label[2:]


@pytest.mark.parametrize("prefix", ["", "in\n\n", "in \r\n \r\n", "within ", "in revised ", "paid ", "less "])
def test_no_isolated_year_or_paragraph_join(prefix):
    text = prefix + "2018"
    with pytest.raises(ValueError):
        mentions(Reference(1, 0, len(text), text))


NAME = "Our " + LABEL.lower()
EARLIER = NAME + " decreased to 28 days in 2019, driven by shorter routes."
LATER = "further decreased to 16 days in 2020"


def progression(prior=EARLIER, event=LATER, gap=" ", wrapped=True):
    return disclosure(subject=NAME, prior=prior, level=event, gap=gap, wrapped=wrapped)


@pytest.mark.parametrize("wrapped", [False, True])
def test_prior_level_witnesses_continuity_without_introducing_an_opening_value(wrapped):
    case = progression(wrapped=wrapped)
    verified = verify(case)
    assert verified.period.endpoint.raw == "16"
    assert not verified.levels and not verified.series and not verified.delta
    assert verified.causal.event.text == NAME + " " + LATER
    assert verified.causal.anchor.text == "local donations"
    _, facts = submit(case, native=True)
    driver, = facts.drivers
    validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)
    original = driver._source_fact
    changed = replace(original.change, source_comparison=verified.causal.excerpt)
    driver._source_fact = replace(original, change=changed)
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)


@pytest.mark.parametrize("kwargs", [
    dict(prior=""), dict(prior=EARLIER.replace("Our", "Their")),
    dict(prior=EARLIER.replace("orders", "sales")),
    dict(prior=EARLIER.replace("decreased", "increased")),
    dict(prior=EARLIER.replace("28", "29")), dict(prior=EARLIER.replace("2019", "2018")),
    dict(prior=EARLIER.replace("28 days", "28 weeks")),
    dict(prior=EARLIER.replace("routes", "routes but later revised")),
    dict(event=LATER.replace("further", "possibly")), dict(event=LATER.replace("16", "18")),
    dict(event=LATER.replace("decreased", "increased")), dict(gap="\n\n"),
    dict(gap=" Another fact. "),
])
def test_progression_requires_a_local_independently_dated_predecessor(kwargs):
    with pytest.raises(ValueError):
        verify(progression(**kwargs))


def test_matching_annual_words_cannot_contradict_the_physical_direction():
    case = progression(prior=EARLIER.replace("decreased", "increased"),
                       event=LATER.replace("decreased", "increased"))
    case[3]["drivers"][0]["movement"]["direction"] = "increase"
    with pytest.raises(ValueError, match="A change in direction"):
        verify(case)


@pytest.mark.parametrize("column", [1, 2])
@pytest.mark.parametrize("field,bad", [
    ("unit", "percent"), ("currency", "EUR"), ("column_id", 0), ("raw_value", "0"),
    ("period_end", "2014-05-31"), ("normalized_value", 123), ("validation_status", "invalid"),
])
def test_previous_and_current_physical_witnesses_are_required(column, field, bad):
    case = progression()
    rows = case[2].observations
    key = list(rows)[column]
    rows[key] = rows[key].model_copy(update={field: bad})
    with pytest.raises(ValueError):
        verify(case)
