"""Separate a named subject, what readers see, and the original evidence for each field."""
import json
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_wording import FullWording
from adaptive_document_agent.agent.reported_source_context import QualifiedSourceCopy
from adaptive_document_agent.agent.retained_page_sources import _check_reference_sources
from adaptive_document_agent.validation.bound_directions import direction_owners, narrative_clauses
from adaptive_document_agent.validation.claim_validator import split_into_clauses
from tests.test_bound_directions import check
from tests.test_exhibit_declarations import ENDPOINTS, OPTIONS, example, parse


def scenario(mode="copied", *, subject="Community facilities", short="The facility",
             source_form="community facility", role="source_condition"):
    name = subject.lower()
    pages = [dict(page=2, text=f"Our {name} serve several towns. The {name} share staff."),
             dict(page=4, text=f"Our {name} were open to visitors throughout May. "
                               f"The {source_form} has a permit."),
             dict(page=7, text="The office was open to visitors. The office has a permit.")]
    d = example()
    d["judgment"].update(subject=subject+" and their continued use", arguments=[], passages=["p2.1"],
        wording=dict(body=f"Can our {name} serve children?", mention=name, link="name"))
    link = dict(kind="reference", antecedent="judgment", antecedent_passage="p2.1",
                passage="p4.1", source_form=source_form, predicate="open to visitors")
    d["qualification"].update(subject=subject, passages=["p4.1"], modifiers=[], role=role,
        wording=dict(body=f"{short} is open to visitors during public events.",
                     mention=subject if mode == "copied" else short,
                     link={"copied":"name", "literal":"reference", "explicit":link}[mode]))
    d["drivers"] = []
    return d, pages


def compile_case(data, pages):
    return compile_exhibit(parse(data), ExhibitPassages(pages), OPTIONS, ENDPOINTS)


def restore(facts, pages):
    record = json.loads(json.dumps(dict(fact_bindings={"x":facts.record()},driver_periods={"x":OPTIONS})))
    copies = [QualifiedSourceCopy.model_validate_json(d.model_dump_json()) for d in facts.drivers]
    page = NS(message=facts.narrative, all_context_evidence=list(facts.proofs), source_context=copies)
    selection = NS(decisions=[NS(insight_id="x", reason=facts.decision.text, page=page)])
    def reopen():
        return restored_decisions(selection, record, dict(source_pages=pages))["x"]
    return record, page, reopen


@pytest.mark.parametrize("role", ["source_condition", "scope_limit", "uncertainty"])
@pytest.mark.parametrize("subject,short,form", [
    ("Training grants", "The grant", "training grant"),
    ("Public libraries", "This library", "public library"),
    ("Regional service centers", "These service centers", "regional service centers"),
    ("Regional service centers", "The center", "regional service center"),
    ("Library network", "That network", "library network"),
])
def test_same_evidence_for_explicit_link_short_mention_and_misplaced_name(role,subject,short,form):
    variants = []
    for mode in ("explicit", "literal", "copied"):
        data, pages = scenario(mode, subject=subject, short=short, source_form=form, role=role)
        original = deepcopy(data)
        facts = compile_case(data, pages)
        edge = facts.limitation.subject_reference
        assert facts.record()["declaration"] == data == original
        assert edge.visible.text == short and edge.visible.link == "reference"
        assert edge.antecedent.text == subject.lower() and edge.subject == subject
        assert edge.source_form.text == form and len(edge.antecedent_names) == 2
        assert edge.predicate.text == edge.source_predicate.text == "open to visitors"
        assert facts.limitation.text == data["qualification"]["wording"]["body"]
        for r in (*edge.antecedent_names, edge.source_form, edge.source_name, edge.source_predicate):
            assert pages[0 if r.page == 2 else 1]["text"][r.start:r.end] == r.text
        record, page, reopen = restore(facts, pages)
        assert reopen() == facts.bound_decision
        assert page._bound_narrative == facts.bound_decision
        variants.append(facts.bound_decision)
    assert variants[0] == variants[1] == variants[2]


@pytest.mark.parametrize("mode", ["literal", "copied", "explicit"])
@pytest.mark.parametrize("short", ["The office", "The visitor", "The regional facility", "The facilit",
                                   "The provider", "The facility-manager", "It", "Office", "Other community facilities"])
def test_neither_a_matching_mention_nor_another_noun_licenses_the_wrong_subject(mode, short):
    with pytest.raises(ValueError):
        compile_case(*scenario(mode, short=short))


@pytest.mark.parametrize("link", ["reference", "name"])
def test_relabelling_part_of_a_different_subject_does_not_license_the_same_predicate(link):
    data, pages = scenario("literal", short="The other facility")
    data["qualification"]["wording"].update(mention="facility", link=link)
    with pytest.raises(ValueError):
        compile_case(data, pages)


def test_an_offset_shift_cannot_hide_a_negation_when_projecting_the_stored_relation():
    facts = compile_case(*scenario())
    q = facts.limitation
    edge = q.subject_reference
    phrase = edge.predicate
    changed = q.text[:phrase.start] + "not " + q.text[phrase.start:]
    moved = replace(phrase, start=phrase.start+4, end=phrase.end+4)
    negated = replace(q, text=changed, end=len(changed), subject_reference=replace(edge, predicate=moved))
    with pytest.raises(ValueError, match="predicate"):
        check(replace(facts, limitation=negated))


@pytest.mark.parametrize("field,wrong", [
    ("antecedent", "qualification"), ("antecedent_passage", "p4.1"), ("passage", "p2.1"),
    ("source_form", "community services"), ("predicate", "open to"),
    ("predicate", "open to visitors throughout May")])
def test_explicit_binding_cannot_fall_back_to_implicit_recovery(field, wrong):
    data, pages = scenario("explicit")
    data["qualification"]["wording"]["link"][field] = wrong
    with pytest.raises(ValueError):
        compile_case(data, pages)


@pytest.mark.parametrize("mutation", [
    lambda d,p: d["judgment"].update(subject="Other community facilities"),
    lambda d,p: d["judgment"]["wording"].update(link="paraphrase"),
    lambda d,p: d["judgment"].update(passages=["p7.1"]),
    lambda d,p: d["qualification"].update(passages=["p7.1"]),
    lambda d,p: d["qualification"].update(subject="Private facilities"),
    lambda d,p: d["qualification"]["wording"].update(mention="Facilities"),
    lambda d,p: d["qualification"]["wording"].update(link="aspect"),
    lambda d,p: d["qualification"]["wording"].update(link="paraphrase"),
    lambda d,p: d["qualification"]["wording"].update(body="The facility is not open to visitors."),
    lambda d,p: d["qualification"]["wording"].update(body="The facility is open to employees."),
    lambda d,p: d["qualification"]["wording"].update(body="The facility is open to visitors. The facility closed."),
    lambda d,p: d["qualification"]["wording"].update(body="The facility and a school are open to visitors."),
    lambda d,p: d["qualification"]["wording"].update(body="It is open to visitors."),
    lambda d,p: d["qualification"]["wording"].update(body="A different facility is open to visitors."),
    lambda d,p: d["judgment"]["wording"].update(body="Can community facilities and local facilities both operate?"),
    lambda d,p: d["judgment"]["wording"].update(body="Can community facilities use community facilities?"),
    lambda d,p: p[1].update(text="Community facilities were open to visitors. The private facility reopened."),
    lambda d,p: p[1].update(text="Community facilities were closed. Another community facility was open to visitors."),
    lambda d,p: p[1].update(text="Community facilities were not open to visitors. One community facility reopened."),
    lambda d,p: p[1].update(text=p[1]["text"]+" Community facilities were open to visitors in April."),
    lambda d,p: p[1].update(text="Community facilities were open to visitors. A community facility-manager joined."),
])
def test_refuse_borrowing_fragmentation_ambiguity_and_changed_claims(mutation):
    data, pages = scenario()
    mutation(data, pages)
    with pytest.raises(ValueError):
        compile_case(data, pages)


@pytest.mark.parametrize("mode", ["copied", "literal", "explicit"])
@pytest.mark.parametrize("field", ["antecedent", "source_subject", "source_form", "visible_prefix", "joint"])
def test_never_reduce_a_more_specific_population_to_the_shared_name(mode, field):
    data, pages = scenario(mode)
    if field == "antecedent":
        pages[0]["text"] = "Only private community facilities allow this."
    elif field == "source_subject":
        pages[1]["text"] = "Private community facilities were open to visitors. The community facility offers tours."
    elif field == "source_form":
        pages[1]["text"] = "Our community facilities were open to visitors. The private community facility offers tours."
    elif field == "joint":
        data["judgment"]["wording"]["body"] = "Can private and community facilities both grow?"
    else:
        data["judgment"]["wording"]["body"] = "Can private community facilities serve children?"
    with pytest.raises(ValueError):
        compile_case(data, pages)


@pytest.mark.parametrize("key", ["visible", "antecedent", "source_name", "source_form", "predicate", "source_predicate"])
def test_stored_coordinates_must_recompile_from_the_unedited_fields(key):
    data, pages = scenario()
    facts = compile_case(data, pages)
    stored, _, reopen = restore(facts, pages)
    stored["fact_bindings"]["x"]["qualification"]["subject_reference"][key]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        reopen()


@pytest.mark.parametrize("which", [0, 1])
def test_publication_rechecks_both_original_pages_and_citations(which):
    data, pages = scenario()
    facts = compile_case(data, pages)
    _, page, reopen = restore(facts, pages)
    bound = reopen()
    originals = [NS(page_number=p["page"], text=p["text"]) for p in pages]
    _check_reference_sources(page, bound, originals)
    originals[which].text = " " + originals[which].text
    with pytest.raises(ValueError, match="source passage"):
        _check_reference_sources(page, bound, originals)
    originals[which].text = pages[which]["text"]
    page.all_context_evidence.pop(which)
    with pytest.raises(ValueError, match="source passage"):
        _check_reference_sources(page, bound, originals)


def test_driver_reference_is_recompiled_separately_from_the_qualification():
    data, pages = scenario("explicit")
    q = data["qualification"]
    q["wording"]["body"] = "reports that the facility is open to visitors."
    q["wording"]["mention"] = "the facility"
    data["drivers"] = [dict(subject=q["subject"],scope=OPTIONS["context_only"],
                             passages=q["passages"],wording=q["wording"],relation="reported_context")]
    data["qualification"] = example()["qualification"]
    pages += [dict(page=6,text="The outreach expansion program uses donated equipment.")]
    facts = compile_case(data, pages)
    assert facts.explanations[0].subject_reference.visible.start == len("reports that ")
    _, page, reopen = restore(facts, pages)
    bound = reopen()
    assert page.source_context[0]._source_fact == facts.explanations[0]
    originals = [NS(page_number=p["page"], text=p["text"]) for p in pages]
    _check_reference_sources(page, bound, originals)
    page.source_context[0].description = "reports that the office is open to visitors."
    with pytest.raises(ValueError, match="driver subject"):
        _check_reference_sources(page, bound, originals)


def test_reference_cannot_suppress_a_historical_claim_or_move_to_another_subject():
    data, pages = scenario(subject="Available hours", short="The hours", source_form="available hours")
    data["qualification"]["wording"]["body"] = "The hours increased sharply."
    pages[1]["text"] = "Available hours increased sharply."
    facts = compile_case(data, pages)
    issue, = check(facts)
    assert issue.code == "directional_contradiction"
    assert issue.claim_start == facts.narrative.index("increased")
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative
    changed = replace(facts.decision, subject="Booked hours")
    with pytest.raises(ValueError, match="Stale"):
        check(replace(facts, decision=changed))


def test_wire_and_direct_bind_require_evidence_for_structured_links():
    data, _ = scenario("explicit")
    defs = declared_schema("x", OPTIONS).model_json_schema()["$defs"]
    assert defs["ReferenceLink"]["additionalProperties"] is False
    assert set(defs["ReferenceLink"]["required"]) == set(data["qualification"]["wording"]["link"])
    full = FullWording.model_validate(data["qualification"]["wording"])
    with pytest.raises(ValueError, match="antecedent"):
        full.bind(data["qualification"]["subject"], full.body)


@pytest.mark.parametrize("label,expected", [
    ("available hours", "available hours"), ("booked hours", "__ambiguous_source_metric__")])
def test_alias_inside_the_reference_is_narrowed_only_to_a_supported_series(label, expected):
    data, pages = scenario(subject="Available hours", short="The hours", source_form="available hours")
    data["qualification"]["wording"]["body"] = "The hours increased sharply."
    pages[1]["text"] = "Available hours increased sharply."
    facts = compile_case(data, pages)
    last = list(narrative_clauses(facts.narrative, facts.bound_decision, split_into_clauses))[-1]
    aliases = {label:["hours"], "workshop hours":["hours"]}
    owner, separate = direction_owners(last, [(10, 19, "increased")], aliases, [(4, 9)], None)
    assert owner == (4, 9, expected) and not separate


def test_ambiguous_sources_require_a_writer_selected_passage():
    data, pages = scenario()
    pages.append(dict(page=8,text="Community facilities need maintenance."))
    data["judgment"]["passages"].append("p8.1")
    with pytest.raises(ValueError, match="unique"):
        compile_case(data, pages)
    data["qualification"] = scenario("explicit")[0]["qualification"]
    assert compile_case(data, pages).limitation.subject_reference.antecedent_passage == "p2.1"


def test_literal_proof_cannot_replace_an_unrelated_antecedent_or_a_count():
    data, pages = scenario("explicit")
    data["qualification"]["wording"]["body"] += " These sites served 135 volunteers."
    facts = compile_case(data, pages)
    from adaptive_document_agent.agent.chart_exhibit_evidence import DisplayEvidence
    shown = DisplayEvidence((), "", "").bind(parse(data), [], facts)
    assert any("135" in p for p in shown.problems)
    edge = facts.limitation.subject_reference
    altered = replace(facts.limitation, subject_reference=replace(edge, antecedent_names=edge.antecedent_names[:1]))
    with pytest.raises(ValueError, match="coordinates"):
        check(replace(facts, limitation=altered))
