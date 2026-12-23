"""Retain physical provenance when a direct explanation continues on the next page."""
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship
from adaptive_document_agent.models import DocumentPage
from adaptive_document_agent.services.claim_facts import ContinuedReference
from tests.test_exhibit_event_subject import EVENT, LINK, single
from tests.test_exhibit_graph import branch
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import submit


TITLE = "COMMUNITY PROJECTS"
FIRST = "renewed subscriptions"
MIDDLE = "more local donations from new members"
LAST = "improved outreach"


def interrupted(*, header=TITLE, footer="– 17 –", next_footer="– 18 –", page=4, split="from",
                extra="", prefix="", end=".", after="", titles=True):
    _, catalog, evidence, plan, copy = single()
    text = f"{prefix}{EVENT}, {LINK} (i) {FIRST}; (ii) {MIDDLE}; and (iii) {LAST}{end}"
    pos = text.index(" " + split + " ") + 1 + len(split)
    left, right = text[:pos], text[pos:].lstrip()
    opening = f"  {TITLE}\n\n" if titles else ""
    heading = f"  {header}\n\n" if titles else ""
    first = f"{opening}{left}{extra}\n\n   {footer}"
    second = f"{heading}{right}{after}\n\n   {next_footer}"
    evidence.pages[0] = DocumentPage(page_number=3, text=first)
    evidence.pages.append(DocumentPage(page_number=page, text=second))
    source = ExhibitPassages([dict(page=3, text=first), dict(page=page, text=second)])
    keys = ["p3.2", f"p{page}.2"] if titles else ["p3.1", f"p{page}.1"]
    plan["judgment"]["passages"] = keys[:1]
    plan["qualification"]["passages"] = keys[:1]
    driver, = plan["drivers"]
    driver["passages"] = keys
    driver["movement"].update(evidence=text, passage=keys[0], anchor="local donations from new members",
                              graph=dict(event=EVENT, selected=2, branches=[
                                  branch(i, 0, "contributes", LINK, reason)
                                  for i, reason in enumerate((FIRST, MIDDLE, LAST), 1)]))
    copy["driver_1"]["phrases"] = [dict(node=i, phrase=reason)
                                  for i, reason in enumerate((FIRST, MIDDLE, LAST), 1)]
    return source, catalog, evidence, plan, copy


def assert_physical(ref, pages):
    if isinstance(ref, ContinuedReference):
        assert ref.first.page + 1 == ref.second.page
        assert_physical(ref.first, pages)
        assert_physical(ref.second, pages)
    else:
        assert ref.page in {3, 4}
        assert pages[ref.page][ref.start:ref.end] == ref.text


@pytest.mark.parametrize("split", ["renewed", "more", "donations", "from", "new", "improved"])
def test_physical_ranges_survive_projection_serialization_and_publication(split):
    case = interrupted(split=split, prefix="Funding had previously remained stable. ",
                       after=" Other receipts declined for different reasons.")
    causal = verify(case).causal
    assert causal.passages == ("p3.2", "p4.2")
    assert isinstance(causal.excerpt, ContinuedReference)
    assert causal.excerpt.text.replace("\n", " ").endswith(LAST + ".")
    assert causal.graph.branches[2].reason.text.replace("\n", " ") == LAST
    assert all(b.link.text == LINK and b.link.page == 3 for b in causal.graph.branches)
    assert causal.anchor.text.replace("\n", " ") == "local donations from new members"
    assert isinstance(causal.anchor, ContinuedReference) == (split in {"donations", "from", "new"})
    page, facts = submit(case, native=True)
    saved = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert saved.project() == page.declaration
    driver, = facts.drivers
    assert [q.page for q in driver.proof_quotes] == [3, 4]
    owner = driver._source_fact
    edge = owner.change
    assert edge.attribution.excerpt == causal.excerpt
    assert owner.record()["change"]["attribution"]["excerpt"]["second"]["page"] == 4
    for ref in (edge.source_comparison, edge.source_direction, edge.source_cause, edge.attribution.anchor,
                edge.attribution.excerpt, edge.period.endpoint.source_name, edge.period.endpoint.source_period,
                *(b.link for b in edge.attribution.graph.branches), *(b.reason for b in edge.attribution.graph.branches),
                *(step.reason for step in edge.attribution.steps)):
        assert_physical(ref, case[0].pages)
    validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)
    stale = replace(causal.excerpt, second=replace(causal.excerpt.second, start=0))
    driver._source_fact = replace(owner, change=replace(edge, attribution=replace(edge.attribution, excerpt=stale)))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)


def test_no_printed_furniture_is_required_when_both_margins_are_empty():
    assert verify(interrupted(titles=False, footer="", next_footer="")).causal.passages == ("p3.1", "p4.1")


@pytest.mark.parametrize("fields", [
    dict(header="DIFFERENT SECTION"), dict(header="Not a heading"), dict(header=TITLE + "\nUncited words"),
    dict(footer="Other intervening text"), dict(footer="– 15 –"), dict(next_footer="19"), dict(page=5),
    dict(extra="\n\nUnquoted material"), dict(end=""), dict(end="", after=" and additional funding."),
    dict(prefix="If confirmed, "), dict(prefix="It was estimated that "), dict(split="(ii)"),
])
def test_only_an_uninterrupted_sentence_with_verified_margins_can_supply_a_cause(fields):
    with pytest.raises(ValueError):
        verify(interrupted(**fields))


@pytest.mark.parametrize("change", [
    "heading", "missing", "reverse", "primary", "stale", "unavailable", "duplicate", "link",
    "spliced", "parent", "omit", "anchor", "period", "subject", "window", "evidence", "other_branch",
])
def test_cross_page_citations_and_roles_are_not_auto_repaired(change):
    case = interrupted()
    driver, = case[3]["drivers"]
    movement = driver["movement"]
    branches = movement["graph"]["branches"]
    pages = case[2].pages
    if change == "heading":
        driver["passages"][1] = "p4.1"
    elif change == "missing":
        driver["passages"].pop()
    elif change == "reverse":
        driver["passages"].reverse()
    elif change == "primary":
        movement["passage"] = "p4.2"
    elif change == "stale":
        pages[-1].text = pages[-1].text.replace("members", "patrons")
    elif change == "unavailable":
        pages.pop()
    elif change == "duplicate":
        pages.append(pages[-1])
    elif change == "link":
        branches[1]["link"] = "mainly due to (ii)"
    elif change == "spliced":
        branches[1]["reason"] = "local donations new members"
    elif change == "parent":
        branches[1]["parent"] = 1
    elif change == "omit":
        branches.pop()
    elif change == "anchor":
        movement["anchor"] = LAST
    elif change == "period":
        movement["graph"]["event"] = EVENT.replace("2020", "2019")
    elif change == "subject":
        movement["source_subject"] = "Our total project grants"
    elif change == "window":
        movement["window"] = "2020"
    elif change == "evidence":
        movement["evidence"] = movement["evidence"].replace("from new", "from older")
    else:
        branches[-1]["reason"] = "outreach"
    with pytest.raises(ValueError):
        verify(case)


def test_publication_checks_both_quotes_and_unquoted_intervening_content():
    case = interrupted()
    _, facts = submit(case, native=True)
    driver, = facts.drivers
    evidence = case[2]
    missing = driver.model_copy(update=dict(continuation_quotes=[]))
    with pytest.raises(ValueError):
        validate_published_change(missing, facts.coordinates, evidence.observations, evidence.pages)
    page = evidence.pages[0]
    page.text = page.text.replace("– 17 –", "Unexpected intervening words")
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
