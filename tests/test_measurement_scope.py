"""A limitation and a historical claim can contain the same surface word."""
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.validation.bound_directions import direction_owners, narrative_clauses
from adaptive_document_agent.validation.claim_validator import split_into_clauses
from tests.test_bound_directions import check
from tests.test_exhibit_declarations import ENDPOINTS, OPTIONS, example, parse


def wording(body, mention, link="name"):
    return dict(body=body, mention=mention, link=link)


def scenario(*, explicit=True, named=False, adjective="expanded", noun="access",
             predicate="is not a direct indicator of", source="Attendance depends on registration."):
    pages = [dict(page=1, text=source), dict(page=2, text="Other sites record time on arrival.")]
    d = example()
    d["drivers"] = []
    d["judgment"].update(subject="Attendance", passages=["p1.1"], arguments=[],
                         wording=wording("Can attendance support further sessions?", "attendance"))
    anchor = "attendance" if named else "this figure"
    obj = adjective + " " + noun
    label = dict(role="excluded_measure", passage="p1.1", source_subject="Attendance",
                 basis="registration", predicate=predicate, excluded=obj)
    d["qualification"].update(subject="Attendance", role="scope_limit", passages=["p1.1"],
        modifiers=[label] if explicit else [], wording=wording(
            f"After registration, {anchor} {predicate} {obj}.", anchor, "name" if named else "reference"))
    return d, pages


def compile_scope(d, pages):
    return compile_exhibit(parse(d), ExhibitPassages(pages), OPTIONS, ENDPOINTS)


@pytest.mark.parametrize("explicit", [True, False])
@pytest.mark.parametrize("named", [True, False])
@pytest.mark.parametrize("adjective", ["expanded", "increased", "rising"])
def test_scope_uses_the_original_basis_without_attributing_the_excluded_concept_to_it(explicit, named, adjective):
    d, pages = scenario(explicit=explicit, named=named, adjective=adjective)
    facts = compile_scope(d, pages)
    edge = facts.limitation.exclusion
    assert edge.source_subject.text == "Attendance" and edge.source_basis.text == "registration"
    assert edge.excluded.text == adjective + " access"
    assert edge.excluded.text not in pages[0]["text"]
    for ref in (edge.source_subject, edge.source_basis):
        assert pages[0]["text"][ref.start:ref.end] == ref.text
    clause = list(narrative_clauses(facts.narrative, facts.bound_decision, split_into_clauses))[-1]
    i = clause.text.index(adjective)
    _, (term,) = direction_owners(clause, [(i, i+len(adjective), adjective)], {}, [], None)
    assert term.owner is facts.limitation and term.proof == edge.source_basis
    assert not check(facts, bullets=[facts.narrative])
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative


def test_writer_selects_the_correct_basis_in_a_multi_sentence_passage():
    text = "Attendance depends on registration. Attendance also depends on eligibility."
    d, pages = scenario(source=text, predicate="does not measure", named=True)
    d["qualification"]["wording"]["body"] = d["qualification"]["wording"]["body"].replace(
        "After registration", "After registration and eligibility checks")
    facts = compile_scope(d, pages)
    assert facts.limitation.exclusion.source_basis.text == "registration"
    assert not check(facts)


@pytest.mark.parametrize("field,wrong", [
    ("passage", "p2.1"), ("basis", "sessions"), ("source_subject", "Access"),
    ("predicate", "is a direct indicator of"), ("excluded", "expanded"), ("excluded", "access")])
def test_changed_declared_edge_has_no_authority(field, wrong):
    d, pages = scenario()
    d["qualification"]["modifiers"][0][field] = wrong
    with pytest.raises(ValueError, match="excluded measure"):
        compile_scope(d, pages)


@pytest.mark.parametrize("source", [
    "Attendance was stable. Separate registration was needed.",
    "Attendance was stable after pre-registration.",
    "Participation depends on registration.",
    "Attendance depends on registration. Registration affects attendance.",
])
def test_legacy_anchors_must_be_distinct_complete_and_unique_in_the_same_source_sentence(source):
    d, pages = scenario(explicit=False, source=source)
    assert compile_scope(d, pages).limitation.exclusion is None


@pytest.mark.parametrize("change", [
    {"role":"source_condition"}, {"role":"uncertainty"}, {"subject":"Staff attendance"},
    {"passages":["p2.1"]}])
def test_another_role_population_or_field_cannot_borrow_the_evidence(change):
    d, pages = scenario()
    d["qualification"].update(change)
    with pytest.raises(ValueError, match="excluded measure"):
        compile_scope(d, pages)


@pytest.mark.parametrize("noun", ["available hours", "available hours by five", "hours in FY2020"])
def test_measured_objects_periods_and_counts_are_not_exempt(noun):
    d, pages = scenario(explicit=False, adjective="increased", noun=noun)
    facts = compile_scope(d, pages)
    if noun == "available hours":
        assert check(facts)
    else:
        assert facts.limitation.exclusion is None


def test_contradictory_trend_retains_original_offset_and_cannot_inherit_an_exclusion():
    facts = compile_scope(*scenario(adjective="increased"))
    body = facts.narrative + " Available hours increased."
    issue, = check(facts, text=body)
    assert issue.code == "directional_contradiction"
    assert issue.claim_start == body.rindex("increased")
    assert check(facts, title="Available hours increased.")
    assert check(facts, bullets=["Available hours increased."])


def test_restore_rebuilds_scope_from_proof_and_rejects_a_moved_reference():
    d, pages = scenario()
    facts = compile_scope(d, pages)
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=[])
    selection = NS(decisions=[NS(insight_id="x", page=page, reason=facts.decision.text)])
    record = json.loads(json.dumps(dict(fact_bindings={"x":facts.record()})))
    assert restored_decisions(selection, record, dict(source_pages=pages))["x"] == facts.bound_decision
    record["fact_bindings"]["x"]["qualification"]["exclusion"]["source_basis"]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection, record, dict(source_pages=pages))
    stale = replace(facts.limitation, subject="Other sites")
    with pytest.raises(ValueError, match="Stale"):
        check(replace(facts, limitation=stale))
