"""Whole comparison locators must identify a unique, independently evidenced component."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_graph import branch, graph
from tests.test_exhibit_plan import scoped, submit


WINDOW = ("Overall funding increased from USD 5 million as of June 30, 2018 "
          "to USD 8 million as of June 30, 2020,")
EFFECT = "an increase of USD 2 million in project grants"
STATEMENT = (WINDOW + " attributable to (i) an increase of USD 1 million in fees due to new courses; "
             "and (ii) " + EFFECT + " driven by local donations.")


def component(statement=STATEMENT, *, window=WINDOW, link="driven by", reason="local donations", extra=""):
    case = whole(statement + extra, "date")
    move = case[3]["drivers"][0]["movement"]
    move.update(window=window, graph=dict(event=statement, selected=3, branches=[
        branch(3, 0, "contributes", link, reason)]))
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy["phrases"] = [dict(node=3, phrase="local donations")]
    return case


@pytest.mark.parametrize("separator", ["; and (ii) ", "; (2)\n", ": "])
def test_whole_locator_proves_the_same_graph_as_its_literal_component_and_retains_the_source(separator):
    statement = STATEMENT.replace("; and (ii) ", separator).replace("in project", "in\nproject")
    case = scoped(component(statement))
    snapshot = deepcopy(case[3])
    direct = scoped(component(statement))
    graph(direct)["event"] = EFFECT
    checked = resolved(case)
    assert checked == resolved(direct)
    assert checked.causal.event.text == EFFECT.replace("in project", "in\nproject")
    assert checked.window.end < checked.causal.event.start < checked.causal.event.end < checked.causal.link.start
    assert checked.causal.link.end < checked.causal.reason.start
    assert checked.delta.text == "USD 2 million"
    assert all(level.source_amount is None for level in checked.levels)
    page, facts = submit(case, native=True)
    assert page.authorship.plan.model_dump() == case[3] == snapshot
    driver, = facts.drivers
    owner = driver._source_fact
    proof = owner.change.attribution
    assert json.loads(proof.declared_graph) == graph(case)
    for ref in (proof.excerpt, proof.window, proof.connector, owner.change.source_delta,
                owner.change.source_comparison, owner.change.source_cause, proof.anchor):
        assert ref.page == 1 and statement[ref.start:ref.end] == ref.text
    pages = [NS(page_number=1, text=statement)]
    validate_published_change(driver, facts.coordinates, case[2].observations, pages)
    stale = replace(owner.change, source_comparison=proof.window)
    driver._source_fact = replace(owner, change=stale)
    with pytest.raises(ValueError, match="Stale"):
        validate_published_change(driver, facts.coordinates, case[2].observations, pages)


@pytest.mark.parametrize("old,new", [
    ("USD 2", "USD 3"), ("USD 2", "EUR 2"), ("USD 2", "USD 1"),
    ("an increase of USD 2", "a decrease of USD 2"), ("USD 2 million", "USD 2 thousand"),
    ("an increase of USD 2", "an expected increase of USD 2"),
    ("in project grants", "in new project grants"), ("in fees", "in project grants"),
    ("driven by", "not driven by"), ("attributable to", "not attributable to"),
    ("due to new courses", "driven by new courses"), ("new courses", "local donations"),
    ("; and (ii)", "; in 2019; and (ii)"), ("; and (ii)", " and"),
    ("grants driven", "grants and subsidies driven"), ("driven by", "driven by other awards and"),
    ("local donations.", "local donations, partly offset by costs."),
    ("due to new courses", "partly offset by costs"), ("driven by", "driven by recent"),
    ("; and (ii)", "; after a proposed cut of USD 3 million and (ii)"),
])
def test_cannot_detach_a_component_or_discard_conflicting_context(old, new):
    assert old in STATEMENT
    with pytest.raises(ValueError):
        resolved(component(STATEMENT.replace(old, new)))


def test_must_keep_the_whole_statement_and_its_own_window():
    for edit in (None, WINDOW[8:], WINDOW.replace("2018", "2019")):
        with pytest.raises(ValueError):
            resolved(component(window=edit))
    case = component()
    graph(case)["event"] = STATEMENT.rstrip(".")
    with pytest.raises(ValueError):
        resolved(case)
    with pytest.raises(ValueError, match="Ambiguous"):
        resolved(component(extra=" This was driven by local donations."))


@pytest.mark.parametrize("text", [
    "It is not true that " + STATEMENT,
    STATEMENT + " This was partially offset by refunds.",
])
def test_cannot_create_a_clean_statement_by_shortening_the_source_excerpt(text):
    case = component()
    source = ExhibitPassages([dict(page=1, text=text)])
    with pytest.raises(ValueError):
        resolved((source, *case[1:]))


def test_an_overlapping_link_is_never_shortened_to_make_the_graph_pass():
    statement = STATEMENT.replace("driven by", "as they received")
    case = component(statement, link="as they", reason="they received local donations")
    snapshot = deepcopy(case[3])
    with pytest.raises(ValueError, match="link and reason overlap"):
        resolved(case)
    assert case[3] == snapshot
    direct = component(statement, link="as they", reason="received local donations")
    assert resolved(direct).causal.link.text == "as they"
