"""Archived declarations acquire evidence while retaining their submitted words and roles."""
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_causality import QuotedMovement, locate
from adaptive_document_agent.agent.exhibit_graph import validate_graph
from adaptive_document_agent.agent.exhibit_legacy_graph import resolve_legacy_graph
from adaptive_document_agent.services.claim_facts import Reference

EFFECT = "Participation increased in 2021"
BRANCHES = ("Participation increased in 2021. This increase was primarily due to "
            "(i) an increase of USD 1.5 million in awards because of sponsors; "
            "and (ii) a decline in fees resulting from subsidies. "
            "This was partially offset by (i) staff shortages; and (ii) an increase of "
            "USD 2.5 million in equipment costs arising from supply delays.")


def resolve(text, phrase):
    page = "Background\n\n" + text
    excerpt = Reference(17, len(page)-len(text), len(page), text)
    plan = QuotedMovement(evidence=text, display_subject="Participation", source_subject="Participation",
                          anchor=phrase, direction="increase", passage="p17.3", window=None)
    original = plan.model_dump()
    anchor = locate(excerpt, phrase)
    event, link, reason, graph = resolve_legacy_graph(excerpt, anchor, plan, "FY2021")
    validate_graph(graph, excerpt, anchor, locate(excerpt, "Participation"))
    assert graph.origin == "legacy"
    assert original == plan.model_dump()
    references = [event, link, reason]
    for branch in graph.branches:
        references.extend([branch.link, branch.reason, branch.measure])
    for ref in references:
        if ref:
            assert ref.page == 17 and ref.text == page[ref.start:ref.end]
    return event, reason, graph


@pytest.mark.parametrize("anchor,node", [
    ("sponsors", 2), ("subsidies", 4), ("staff shortages", 5), ("supply delays", 7),
])
def test_one_physical_disclosure_supports_separate_paths_and_opposite_polarities(anchor, node):
    event, reason, graph = resolve(BRANCHES, anchor)
    assert event.text == EFFECT + ". This increase was"
    assert reason.text.startswith("(i) an increase") and reason.text.endswith("supply delays.")
    assert graph.selected == node
    assert [(b.parent, b.role) for b in graph.branches] == [
        (0, "contributes"), (1, "contributes"), (0, "contributes"), (3, "contributes"),
        (0, "offsets"), (0, "offsets"), (6, "contributes")]
    assert [(b.direction, b.measure.text) for b in graph.branches if b.measure] == [
        ("increase", "awards"), ("decrease", "fees"), ("increase", "equipment costs")]
    assert graph.branches[0].link == graph.branches[2].link
    counter, nested = graph.path(7)
    assert counter.link.text == "partially offset by"
    assert nested.link.text == "arising from"
    assert "USD 2.5 million" in counter.reason.text
    assert not any("equipment" in b.reason.text for b in graph.path(2))


def test_a_non_selected_sibling_still_requires_its_own_source():
    _, _, graph = resolve(BRANCHES, "sponsors")
    peer = replace(graph.branches[-1], reason=replace(graph.branches[-1].reason, text="higher prices"))
    bad = replace(graph, branches=(*graph.branches[:-1], peer))
    excerpt = Reference(17, 12, len(BRANCHES)+12, BRANCHES)
    with pytest.raises(ValueError, match="Detached"):
        validate_graph(bad, excerpt, locate(excerpt, "sponsors"))


def test_parallel_changes_keep_their_individual_signs_and_only_one_has_subcauses():
    text = (EFFECT + " due to membership growth, as well as a decline in charges "
            "resulting from donations, fundraising and new contracts.")
    _, _, graph = resolve(text, "new contracts")
    assert [(n.direction, n.parent) for n in graph.branches] == [
        ("increase", 0), ("decrease", 0), (None, 2), (None, 2), (None, 2)]
    assert [b.node for b in graph.path(graph.selected)] == [2, 5]
    assert graph.branches[1].measure.text == "charges"


@pytest.mark.parametrize("anchor", ["donations", "fundraising", "new contracts"])
def test_list_members_keep_the_same_parent_under_reflow(anchor):
    text = EFFECT + " as a\nresult of donations, fundraising, and new contracts."
    _, _, graph = resolve(text, anchor)
    assert len(graph.branches) == 3
    assert all(b.parent == 0 and b.link.text == "as a\nresult of" for b in graph.branches)
    assert anchor in graph.path(graph.selected)[0].reason.text


def test_compound_anchor_is_preserved_as_one_attested_reason():
    text = EFFECT + " because of donations, sponsorship and new contracts."
    _, _, graph = resolve(text, "donations, sponsorship and new contracts")
    branch, = graph.branches
    assert branch.node == graph.selected and branch.reason.text == "donations, sponsorship and new contracts."


def test_inline_offset_is_not_a_cause_of_the_previous_list_member():
    text = EFFECT + " due to new venues, partly offset by cancellations because of rain."
    _, _, graph = resolve(text, "rain")
    assert [(b.role, b.parent) for b in graph.branches] == [
        ("contributes", 0), ("offsets", 0), ("contributes", 2)]
    assert graph.path(graph.selected)[0].role == "offsets"


@pytest.mark.parametrize("text", [
    "This was partly offset by cancellations due to rain.",
    EFFECT + " due to grants. Staff numbers decreased. This was partly offset by rain.",
    EFFECT + " due to grants. This decrease was partially offset by cancellations due to rain.",
    EFFECT + " due to grants. Attendance costs were offset by cancellations due to rain.",
    EFFECT + " due to grants, not partly offset by rain.",
    EFFECT + " due to (a) grants; (b) subsidies; the director discussed rain.",
    EFFECT + " due to promotions; the director discussed rain.",
    EFFECT + " due to promotions. The director discussed rain.",
    EFFECT + " due to a decline in fees while fees increased because of rain.",
    EFFECT + " concurrent with rain.",
])
def test_disconnected_or_contradictory_explanations_do_not_attach(text):
    with pytest.raises(ValueError):
        resolve(text, "rain")
