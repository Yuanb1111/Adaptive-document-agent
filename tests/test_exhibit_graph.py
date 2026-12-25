"""Native graph declarations, independent of the historical excerpt reader."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_declarations import _matches
from adaptive_document_agent.agent.exhibit_plan import Authorship, ExhibitPlan, plan_schema, wording_schema
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from adaptive_document_agent.services.llm.gateway import LLMGateway
from tests.test_change_series import FLOW
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_plan import scoped, submit


def branch(node, parent, role, link, reason, direction=None, measure=None):
    return dict(node=node, parent=parent, role=role, link=link, reason=reason,
                direction=direction, measure=measure)


def graph_case():
    event = FLOW.split(", mainly due to")[0]
    text = (event + ", which the trust traced to an increase in renewals sustained by local donations "
            "and new volunteers, and regional grants, partly offset by a decrease in subscriptions "
            "owing to delayed permits.")
    case = whole(text)
    drivers = case[3]["drivers"]
    movement = drivers[0]["movement"]
    movement.update(anchor="delayed permits", graph=dict(event=event, selected=60, branches=[
        branch(10, 0, "contributes", "which the trust traced to", "an increase in renewals",
               "increase", "renewals"),
        branch(20, 10, "contributes", "sustained by", "local donations"),
        branch(30, 10, "contributes", "sustained by", "new volunteers"),
        branch(40, 0, "contributes", "which the trust traced to", "regional grants"),
        branch(50, 0, "offsets", "partly offset by", "a decrease in subscriptions",
               "decrease", "subscriptions"),
        branch(60, 50, "contributes", "owing to", "delayed permits")]))
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy["phrases"] = [dict(node=b["node"], phrase=b["measure"] or b["reason"])
                       for b in movement["graph"]["branches"]]
    return case


def graph(case):
    return case[3]["drivers"][0]["movement"]["graph"]


def test_copy_budget_counts_signed_roles_and_never_drops_focus_or_offset_groups():
    from adaptive_document_agent.agent.exhibit_graph_copy import BranchPhrase, graph_length_options, project_phrases

    case = graph_case()
    openings = {"statement": dict(opening="reports that cash increased", links=["due to", "through"])}
    movement = ExhibitPlan.model_validate(case[3]).drivers[0].movement
    assert graph_length_options(movement.graph, openings) is None
    branches = graph(case)["branches"]
    branches[1]["reason"] = ("additional restricted support " * 16).strip()
    movement = ExhibitPlan.model_validate(case[3]).drivers[0].movement
    sizes = graph_length_options(movement.graph, openings)
    option = sizes["compact_option"]
    assert option["null_nodes"] == [20, 30]
    phrases = [BranchPhrase(node=b["node"], phrase=None if b["node"] in option["null_nodes"]
                            else b["measure"] or b["reason"]) for b in branches]
    text = project_phrases(movement.graph, phrases, movement.anchor)
    assert len(text) == option["reason_length"] <= sizes["reason_budget"] < sizes["full_phrases_length"]
    assert "partly offset by a decrease in subscriptions (due to delayed permits)" in text
    branches[2].update(role="offsets", link="partly offset by")
    movement = ExhibitPlan.model_validate(case[3]).drivers[0].movement
    assert "compact_option" not in graph_length_options(movement.graph, openings)


def test_only_the_graph_contract_is_advertised():
    case = graph_case()
    schema = plan_schema(["a"]).wire_schema()
    defs = schema["$defs"]
    assert "graph" in defs["Movement"]["required"]
    assert set(defs["GraphDeclaration"]["required"]) == {"event", "branches", "selected"}
    assert set(defs["BranchDeclaration"]["required"]) == set(graph(case)["branches"][0])
    assert "QuotedMovement" not in defs
    copy = wording_schema({"a": ExhibitPlan.model_validate(case[3])}).wire_schema()
    assert "GraphCopy" in copy["$defs"] and "CauseCopy" not in copy["$defs"]
    assert "phrases" in copy["$defs"]["GraphCopy"]["required"]
    del graph(case)["branches"][0]["role"]
    with pytest.raises(ValidationError):
        ExhibitPlan.model_validate(case[3])


@pytest.mark.parametrize("native", [True, False])
def test_authored_edges_are_located_without_guessing_connectors_or_truncating_the_offset(native):
    case = scoped(graph_case())
    raw = deepcopy(case[3])
    with (patch.object(LLMGateway, "replays_responses", False),
          patch("adaptive_document_agent.agent.exhibit_legacy_graph.resolve_legacy_graph", side_effect=AssertionError),
          patch("adaptive_document_agent.agent.exhibit_causality._link_positions", side_effect=AssertionError)):
        page, facts = submit(case, native=native)
        assert page.authorship.plan.model_dump() == raw
        assert Authorship.model_validate_json(page.authorship.model_dump_json()).project() == page.declaration
        source, _, evidence, _, _ = case
        driver, = facts.drivers
        fact = driver._source_fact
        proof = fact.change.attribution
        assert proof.graph.selected == 60 and proof.graph.origin == "declared"
        assert [b.role for b in proof.graph.path(60)] == ["offsets", "contributes"]
        assert "an increase in renewals (due to local donations and new volunteers)" in fact.text
        assert "and regional grants, partly offset by a decrease in subscriptions (due to delayed permits)." in fact.text
        for b in proof.graph.branches:
            for ref in (b.reason, b.link, b.measure):
                if ref:
                    assert source.pages[ref.page][ref.start:ref.end] == ref.text
        assert _matches(json.loads(json.dumps(fact.record())), fact)
        pages = [NS(page_number=1, text=source.pages[1])]
        validate_published_change(driver, facts.coordinates, evidence.observations, pages)
        first, *rest = proof.graph.branches
        for altered in (replace(proof.graph, selected=20), replace(proof.graph, branches=tuple(rest)),
                        replace(proof.graph, branches=(replace(first, role="offsets"), *rest))):
            driver._source_fact = replace(fact, change=replace(fact.change, attribution=replace(proof, graph=altered)))
            with pytest.raises(ValueError, match="Stale"):
                validate_published_change(driver, facts.coordinates, evidence.observations, pages)


@pytest.mark.parametrize("index,change", [
    (0, {"parent": 20}), (0, {"parent": 999}), (1, {"node": 10}), (1, {"parent": 20}),
    (0, {"direction": "decrease"}), (0, {"measure": "grants"}), (0, {"measure": None}),
    (0, {"link": "unstated cause"}), (3, {"reason": "unreported grant"}),
    (1, {"reason": "local donations and new volunteers"}), (2, {"reason": "local donations"}),
    (1, {"parent": 40}), (2, {"parent": 0}), (4, {"role": "contributes"}),
    (3, {"role": "offsets"}), (5, {"parent": 10}), (4, {"link": "due to"}),
    (5, {"reason": "partly offset by"}), (5, {"reason": "subscriptions"}),
])
def test_unsupported_edges_block_the_whole_request_before_wording(index, change):
    case = graph_case()
    graph(case)["branches"][index].update(change)
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("edit", ["missing", "duplicate", "unbound", "swap", "flip", "change", "detach"])
def test_author_cannot_hide_reverse_or_move_an_offset_during_copy(edit):
    case = graph_case()
    word = case[4]["driver_1"]["phrases"]
    if edit == "missing":
        word.pop(4)
    elif edit == "duplicate":
        word.append(dict(word[0]))
    elif edit == "unbound":
        word[1]["node"] = 29
    elif edit == "swap":
        word[1]["phrase"], word[5]["phrase"] = word[5]["phrase"], word[1]["phrase"]
    elif edit == "flip":
        word[4]["phrase"] = "an increase in subscriptions"
    elif edit == "detach":
        word[5]["phrase"] = "permits"
    else:
        word[1]["phrase"] = "unreported income"
    with pytest.raises(LLMResponseError):
        submit(case)


def test_selected_reason_does_not_determine_polarity_or_move_its_siblings():
    case = graph_case()
    edge = resolved(case).causal
    case[3]["drivers"][0]["movement"]["anchor"] = "new volunteers"
    graph(case)["selected"] = 30
    other = resolved(case).causal
    assert other.graph.branches == edge.graph.branches
    assert other.graph.selected == 30 and edge.graph.selected == 60
    case[4]["driver_1"]["phrases"].reverse()
    _, facts = submit(case)
    assert "partly offset by a decrease in subscriptions" in facts.explanations[0].text


def test_legacy_offset_anchor_never_becomes_the_main_reason():
    text = FLOW.split("local donations")[0] + "new awards, partly offset by local donations."
    case = whole(text)
    checked = resolved(case)
    assert checked.causal.graph.path(checked.causal.graph.selected)[0].role == "offsets"
    with pytest.raises(ValueError, match="offset"):
        submit(case)
    case[4]["driver_1"]["reason"] = checked.writing_data(ExhibitPlan.model_validate(case[3]).drivers[0].movement)["graph_reason"]
    assert "partly offset by local donations" in submit(case)[1].explanations[0].text


@pytest.mark.parametrize("native", [True, False])
def test_new_generation_cannot_fall_back_to_an_archive_without_a_graph(native):
    with patch.object(LLMGateway, "replays_responses", False), pytest.raises(LLMResponseError):
        submit(scoped(whole()), native=native)


def test_focus_is_a_source_node_even_when_opposite_branches_share_the_same_words():
    event = FLOW.split(", mainly due to")[0]
    case = whole(event + ", due to renewals owing to local support, offset by cancellations "
                 "owing to loss of local support.")
    movement = case[3]["drivers"][0]["movement"]
    movement.update(anchor="local support", graph=dict(event=event, selected=4, branches=[
        branch(1, 0, "contributes", "due to", "renewals"),
        branch(2, 1, "contributes", "owing to", "local support,"),
        branch(3, 0, "offsets", "offset by", "cancellations"),
        branch(4, 3, "contributes", "owing to", "loss of local support")]))
    edge = resolved(case).causal
    first, second = edge.graph.branches[1::2]
    assert first.link.end < first.reason.start < second.link.start < edge.anchor.start
    assert second.reason.start <= edge.anchor.start < second.reason.end
    graph(case)["selected"] = 2
    assert resolved(case).causal.anchor.end < second.link.start
    graph(case)["selected"] = 1
    with pytest.raises(ValueError):
        resolved(case)


def test_a_nested_counterweight_stays_under_its_own_parent_when_the_copy_is_shortened():
    event = FLOW.split(", mainly due to")[0]
    case = whole(event + ", driven by renewals boosted by awards but tempered by delays, and local donations.")
    move = case[3]["drivers"][0]["movement"]
    move.update(anchor="awards", graph=dict(event=event, selected=2, branches=[
        branch(1, 0, "contributes", "driven by", "renewals"),
        branch(2, 1, "contributes", "boosted by", "awards"),
        branch(3, 1, "offsets", "tempered by", "delays"),
        branch(4, 0, "contributes", "driven by", "local donations")]))
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy["phrases"] = [dict(node=b["node"], phrase=b["reason"] if b["node"] != 4 else None)
                       for b in graph(case)["branches"]]
    _, facts = submit(case)
    fact, = facts.explanations
    assert "factors including renewals (due to awards, offset by delays)." in fact.text
    assert len(fact.change.attribution.graph.branches) == 4


@pytest.mark.parametrize("hidden", [[50], [60], [10], [10, 20, 30, 40]])
def test_copy_may_not_hide_offsets_focus_parent_or_all_contributors(hidden):
    case = graph_case()
    for p in case[4]["driver_1"]["phrases"]:
        if p["node"] in hidden:
            p["phrase"] = None
    with pytest.raises(LLMResponseError):
        submit(case)


@pytest.mark.parametrize("suffix,link", [
    (". Local costs increased due to awards.", "due to"),
    (", not due to awards.", "due to"),
    (", due to the delay due to awards.", "due to"),
    (", due to awards, partially offset by lost contracts.", "due to"),
    (", alongside awards.", "alongside"),
])
def test_an_unrelated_negated_ambiguous_or_incomplete_graph_cannot_authorize_copy(suffix, link):
    event = FLOW.split(", mainly due to")[0]
    case = whole(event + suffix)
    case[3]["drivers"][0]["movement"].update(anchor="awards", graph=dict(
        event=event, selected=1, branches=[branch(1, 0, "contributes", link, "awards")]))
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("reason,phrase,sign,measure", [
    ("local donations in January 2020", "local donations", None, None),
    ("an increase in renewals in 2020", "renewals", "increase", "renewals in 2020"),
])
def test_qualitative_copy_keeps_the_selected_subject_and_retains_dated_source(reason, phrase, sign, measure):
    event = FLOW.split(", mainly due to")[0]
    case = whole(event + ", due to " + reason + ".")
    move = case[3]["drivers"][0]["movement"]
    move.update(anchor=reason, graph=dict(event=event, selected=1, branches=[
        branch(1, 0, "contributes", "due to", reason, sign, measure)]))
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy["phrases"] = [dict(node=1, phrase=phrase)]
    _, facts = submit(case)
    fact, = facts.explanations
    assert "2020" not in fact.text and phrase in fact.text
    assert fact.change.attribution.anchor.text == reason
    assert fact.change.attribution.graph.branches[0].reason.text == reason
    if sign:
        move["anchor"] = "an increase"
        with pytest.raises(ValueError):
            resolved(case)


def test_a_new_side_branch_after_a_deep_explanation_can_reuse_the_same_parent():
    event = FLOW.split(", mainly due to")[0]
    case = whole(event + ", driven by renewals supported by donations owing to tax relief "
                 "and reinforced by new awards.")
    move = case[3]["drivers"][0]["movement"]
    move.update(anchor="tax relief", graph=dict(event=event, selected=3, branches=[
        branch(1, 0, "contributes", "driven by", "renewals"),
        branch(2, 1, "contributes", "supported by", "donations"),
        branch(3, 2, "contributes", "owing to", "tax relief"),
        branch(4, 1, "contributes", "reinforced by", "new awards")]))
    result = resolved(case).causal.graph
    assert [b.node for b in result.path(3)] == [1, 2, 3]
    assert [b.node for b in result.path(4)] == [1, 4]
