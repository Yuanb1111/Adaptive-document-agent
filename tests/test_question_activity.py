"""A measured subject and a sourced purpose can occur in one feasibility question."""
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.services.claim_facts import Reference, Role
from adaptive_document_agent.services.source_condition_facts import accompanying_activity
from adaptive_document_agent.validation.bound_directions import direction_owners, narrative_clauses
from adaptive_document_agent.validation.claim_validator import split_into_clauses
from tests.test_bound_directions import check
from tests.test_exhibit_declarations import ENDPOINTS, OPTIONS, ROWS, example, parse, words
from tests.test_topic_coverage_review import _observation


TEXT = "The library reserved staff time for service\nexpansion in rural districts."
QUESTION = " remain adequate alongside service expansion?"


def build(source=TEXT, *, predicate=QUESTION, concept="Staffing capacity", modal="Can "):
    data = example()
    data["judgment"].update(subject=concept, role="decision_criterion", arguments=[],
                             wording=words(modal, "available hours", predicate))
    data["qualification"].update(subject="Shift coverage", modifiers=[],
                                 wording=words("", "Shift coverage", " remains uncertain."))
    data["drivers"] = []
    pages = [dict(page=5, text=source),
             dict(page=6, text="Shift coverage requires staff time for service expansion.")]
    return compile_exhibit(parse(data), ExhibitPassages(pages), OPTIONS, ENDPOINTS)


def bind(facts):
    s = next(narrative_clauses(facts.narrative, facts.bound_decision, split_into_clauses))
    a = s.text.index("expansion")
    m = facts.decision.mention
    return direction_owners(s, [(a, a+9, "expansion")], {"available hours": ["Available hours"]},
                            [(m.start, m.end)], None)


@pytest.mark.parametrize("concept", ["Available hours", "Staffing capacity"])
@pytest.mark.parametrize("predicate", ["remain adequate alongside", "be sustainable amid",
                                        "stay manageable during", "remain sufficient throughout"])
def test_measured_row_cannot_acquire_an_adjunct_purpose(concept, predicate):
    facts = build(predicate=f" {predicate} service expansion?", concept=concept)
    assert not check(facts, bullets=[facts.narrative])
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative
    anchor, (claim,) = bind(facts)
    assert not anchor and not claim.problem and claim.owner == facts.decision
    assert claim.proof.page == 5 and claim.proof.text == "for service\nexpansion"
    assert TEXT[claim.proof.start:claim.proof.end] == claim.proof.text
    assert facts.narrative[claim.start:claim.end] == "expansion"


@pytest.mark.parametrize("source", [
    "The report recorded service expansion.", "Staff time is available for expansion.",
    "Supplies for service expansion costs.", "No time was reserved for service expansion.",
    "Resources went to other tasks, not for service expansion.", "The library reserved staff time.",
    "The team reserved time for regional service expansion.", TEXT + " " + TEXT,
    TEXT.replace("service", "equipment"), TEXT.replace("expansion", "growth"),
])
def test_ambiguous_missing_negated_and_other_field_evidence_do_not_bind(source):
    facts = build(source)
    assert not bind(facts)[1]
    assert any(i.offending_direction == "expansion" for i in check(facts))


@pytest.mark.parametrize("tail", [
    " increased alongside service expansion?", " remain adequate alongside expansion?",
    " remain adequate alongside service expansion in 2019?",
    " remain adequate alongside service expansion of five percent?",
    " remain adequate alongside reported service expansion?",
    " remain adequate alongside service expansion or demand?",
    " remain adequate alongside service expansion.", " remain adequate alongside service expansion costs?",
    " remain adequate alongside available hours expansion?",
    " remain adequate alongside supplies and service expansion?",
])
def test_no_inheritance_by_different_or_measured_predicates(tail):
    source = TEXT + " Staff reserved time for available hours expansion and for reported service expansion."
    facts = build(source, predicate=tail)
    assert not bind(facts)[1]


def test_visible_second_series_and_stale_copy_stay_subject_to_ordinary_validation():
    facts = build()
    more = [_observation("Service", "FY2019", 70), _observation("Service", "FY2020", 10)]
    assert check(facts, ROWS + more)
    assert check(facts, text=facts.narrative.replace("uncertain", "unknown"))
    assert check(facts, title="Available hours showed expansion.")
    assert check(facts, text=facts.narrative + " Available hours showed expansion.")


def test_never_combine_sources_or_reuse_across_roles_coordinates_and_bindings():
    facts = build()
    owner = facts.decision
    start = owner.text.index("expansion")
    end = start + len("expansion")
    first = Reference(8, 70, 81, "for service")
    second = Reference(9, 0, 9, "expansion")
    assert not accompanying_activity(replace(owner, evidence=(first, second)), start, end)
    assert not accompanying_activity(replace(owner, role=Role.LIMITATION), start, end)
    assert not accompanying_activity(owner, start + 1, end)
    assert not accompanying_activity(owner, start, end - 1)
    section = next(narrative_clauses(facts.narrative, facts.bound_decision, split_into_clauses))
    assert not direction_owners(replace(section, arguments=(owner,)), [(start,end,"expansion")],
                                {"available hours":["Available hours"]}, [(4,19)], None)[1]
