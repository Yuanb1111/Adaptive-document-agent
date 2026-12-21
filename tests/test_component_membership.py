"""A typed part/whole link never validates a second count or a different subject."""
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.reported_source_context import (
    QualifiedSourceCopy, qualified_source_statement, reported_source_components)
from adaptive_document_agent.services.component_membership import membership_conditions
from tests.test_exhibit_declarations import ENDPOINTS, OPTIONS, PAGES, example, parse


def scenario(*, explicit=True, phrase="is one part of the curriculum", label="workshop",
             proof="The curriculum includes a workshop and a tutorial.", shared=""):
    sources = PAGES + [dict(page=7, text=f"The workshop{shared} is discussed in the program."),
                       dict(page=8, text=proof), dict(page=9, text="Tutorial sessions are optional.")]
    data = example()
    link = dict(kind="component_of", component_driver=1)
    if explicit:
        link.update(passage="p8.1", component_passage="p7.1", source_component="workshop",
                    source_whole="curriculum", source_link="includes", predicate=phrase)
    scope = OPTIONS["single_periods"][0]
    a, b = "workshop" + shared, "curriculum" + shared
    data["drivers"] = [
        dict(subject=a, scope=scope, relation="reported_context", passages=["p7.1"],
             wording=dict(body=f"describes {a} at the local school.", mention=a, link="name")),
        dict(subject=b, scope=scope, relation=link, passages=["p8.1"],
             wording=dict(body=f"reports that {label} {phrase}.", mention=b, link="name"))]
    return data, sources


def compile_members(d, sources):
    return compile_exhibit(parse(d), ExhibitPassages(sources), OPTIONS, ENDPOINTS)


def accepted(items, *, evidence=None):
    statements = [qualified_source_statement(d) for d in items]
    quotes = [q for d in items for q in d.proof_quotes] if evidence is None else evidence
    visible = "Independent finding. " + " ".join(statements)
    _, parts = reported_source_components(visible, quotes, periods=OPTIONS["single_periods"], declared=items)
    return statements[-1] in parts


@pytest.mark.parametrize("explicit", [True, False])
@pytest.mark.parametrize("word", ["part", "element", "component", "constituent"])
def test_two_owners_retain_literal_proof_and_only_the_membership_determiner(explicit, word):
    d, sources = scenario(explicit=explicit, phrase=f"is one {word} of the curriculum")
    facts = compile_members(d, sources)
    part, whole = facts.explanations
    edge = whole.membership
    assert edge.component_subject == part.subject
    assert edge.source_whole.text == whole.subject and edge.source_component.text == part.subject
    assert edge.source_link.text == "includes" and edge.component_proof.page == 7
    assert edge.passage == "p8.1" and edge.component_passage == "p7.1"
    for ref in (edge.source_whole, edge.source_link, edge.source_component):
        assert sources[3]["text"][ref.start:ref.end] == ref.text
    condition, = membership_conditions(facts.drivers, 1, whole.text, accepted={0})
    assert whole.text[condition.start:condition.end] == condition.text == "one"
    assert condition.component_driver == 1 and condition.scope == part.scope
    assert accepted(facts.drivers)
    assert f"one {word}" in qualified_source_statement(facts.drivers[1])
    assert not accepted(facts.drivers[1:])
    assert not accepted(facts.drivers, evidence=facts.drivers[1].proof_quotes)


def test_shared_measure_is_removed_only_for_matching_distinct_source_categories():
    d, sources = scenario(shared=" attendance", phrase="as one member of the broader program",
                          proof="Attendance for the curriculum includes a workshop and a tutorial.")
    d["drivers"][1]["wording"]["body"] = (
        "reports curriculum attendance includes workshop and tutorial activity, "
        "with workshop as one member of the broader program.")
    facts = compile_members(d, sources)
    edge = facts.explanations[1].membership
    assert edge.component_subject == "workshop attendance" and edge.source_component.text == "workshop"
    assert accepted(facts.drivers)


def test_explicit_source_relationship_can_name_the_component_first():
    d, sources = scenario(proof="The workshop belongs to the curriculum.")
    d["drivers"][1]["relation"]["source_link"] = "belongs to"
    facts = compile_members(d, sources)
    edge = facts.explanations[1].membership
    assert edge.source_component.end < edge.source_link.start < edge.source_whole.start
    assert accepted(facts.drivers)


def test_no_implicit_population_or_shared_measure_from_a_neighbouring_source():
    d, sources = scenario(shared=" attendance", phrase="is one part of the curriculum attendance")
    sources.append(dict(page=10, text="Attendance is reported for the school."))
    d["drivers"][1]["passages"].append("p10.1")
    with pytest.raises(ValueError, match="membership"):
        compile_members(d, sources)


def test_neighbouring_names_without_a_link_cannot_be_declared_a_composition():
    d, sources = scenario(proof="The curriculum and the workshop are open for registration.")
    d["drivers"][1]["relation"]["source_link"] = "and"
    with pytest.raises(ValueError, match="membership"):
        compile_members(d, sources)


def test_cannot_replace_the_earlier_driver_by_an_unbound_copy_with_identical_words():
    a, b = compile_members(*scenario()).drivers
    detached = QualifiedSourceCopy.model_validate_json(a.model_dump_json())
    assert not accepted([detached, b])
    text = "An independent finding. " + qualified_source_statement(b)
    _, parts = reported_source_components(text, a.proof_quotes + b.proof_quotes,
        periods=OPTIONS["single_periods"], declared=[a, b])
    assert not parts


@pytest.mark.parametrize("phrase", [
    "is one percent of the curriculum", "is one week of the curriculum",
    "is one unit of the curriculum", "is one of two parts of the curriculum",
    "is only one component of the curriculum", "is 1 part of the curriculum",
    "is two parts of the curriculum", "is twenty-one parts of the curriculum",
    "is one part of the curriculum, with one additional class",
    "is one part of the curriculum, with 15 classes",
    "is one part of the curriculum, averaging one day",
    "is one part of the curriculum, up by one percent"])
def test_real_numbers_and_independent_occurrences_remain_claims(phrase):
    facts = compile_members(*scenario(explicit=False, phrase=phrase))
    assert not accepted(facts.drivers)


@pytest.mark.parametrize("proof", [
    "The curriculum includes tutoring. A workshop was held.",
    "The curriculum excludes the workshop.", "The curriculum does not include a workshop.",
    "The curriculum and workshop were both popular.", "The curriculum includes tutoring.",
    "The workshop includes the curriculum.", "The curriculum includes a pre-workshop event.",
    "The curriculum includes a workshop. The curriculum also includes a workshop."])
def test_cannot_invent_a_relationship_from_unrelated_or_ambiguous_proofs(proof):
    facts = compile_members(*scenario(explicit=False, proof=proof))
    assert not facts.explanations[1].membership and not accepted(facts.drivers)


@pytest.mark.parametrize("key,value", [
    ("component_passage", "p8.1"), ("passage", "p7.1"), ("source_link", "excludes"),
    ("source_component", "tutorial"), ("source_whole", "workshop"), ("predicate", "one part")])
def test_an_explicit_relation_cannot_borrow_another_source_or_label(key, value):
    d, sources = scenario()
    d["drivers"][1]["relation"][key] = value
    with pytest.raises(ValueError, match="membership"):
        compile_members(d, sources)


@pytest.mark.parametrize("relation", ["reported_context", "definition",
    dict(kind="partly_offsets", component_driver=1), dict(kind="contributes_to", component_driver=1)])
def test_words_alone_never_establish_membership(relation):
    d, sources = scenario()
    d["drivers"][1]["relation"] = relation
    assert not accepted(compile_members(d, sources).drivers)


@pytest.mark.parametrize("which", [0, 1])
@pytest.mark.parametrize("change", ["quote", "scope", "description"])
def test_changing_either_visible_end_invalidates_the_runtime_binding(which, change):
    facts = compile_members(*scenario())
    a, b = facts.drivers
    assert accepted((a, b))
    if change == "scope":
        facts.drivers[which].scope = OPTIONS["single_periods"][1]
    elif change == "quote":
        facts.drivers[which].quote.page += 1
    else:
        facts.drivers[which].description += " A correction."
    assert not accepted(facts.drivers)


def test_recompile_private_links_from_current_originals_and_reject_stale_shared_proof():
    d, sources = scenario()
    facts = compile_members(d, sources)
    saved = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    source_context = [QualifiedSourceCopy.model_validate_json(item.model_dump_json()) for item in facts.drivers]
    assert not accepted(source_context)
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=source_context)
    selection = NS(decisions=[NS(insight_id="i", page=page, reason=facts.decision.text)])
    context = dict(source_pages=sources)
    assert restored_decisions(selection, saved, context)["i"] == facts.bound_decision
    assert accepted(source_context)
    saved["fact_bindings"]["i"]["drivers"][1]["explanation"]["membership"]["source_link"]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection, saved, context)
