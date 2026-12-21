"""A planned use of a resource and a measured change have separate owners."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.chart_interpretation import write_selected_exhibits
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.services.claim_facts import Role
from tests.test_exhibit_declarations import example, words, OPTIONS, ENDPOINTS, ROWS
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_subject_predicates import build, errors
from tests.test_topic_coverage_review import _observation


SOURCE = "Site requirements vary. Service expansion plans require available\nhours and extra staff."
PAGES = [dict(page=5, text=SOURCE), dict(page=6, text="Site coverage is uncertain.")]
OBJECT = "training and service expansion projects"


def application(*, explicit=True):
    data = example()
    use = dict(role="resource_use", passage="p5.1", source_resource="available hours",
               source_purpose="service expansion plans", action="can support", purpose=OBJECT,
               term="expansion")
    data["judgment"].update(subject="Available hours for " + OBJECT,
        wording=words("Test whether ", "available hours", " and extra staff can support " + OBJECT + "."),
        arguments=[use] if explicit else [])
    data["qualification"].update(subject="Site coverage", role="uncertainty", modifiers=[],
                                  wording=words("", "Site coverage", " is uncertain."))
    data["drivers"] = []
    return data


def test_omitted_argument_and_native_declaration_produce_same_evidence_without_rewriting():
    original = application(explicit=False)
    snapshot = deepcopy(original)
    old = build(original, PAGES)
    wire = application()
    # Compare the same source span. An explicit declaration may also name
    # the longer phrase "service expansion plans", including its qualifier.
    wire["judgment"]["arguments"][0]["source_purpose"] = "expansion plans"
    gateway = strict_gateway(dict(f1=wire))
    response = write_selected_exhibits(gateway, [], ["f1"], {},
                                       catalog={"f1":dict(rows=[], driver_periods=OPTIONS)})
    with patch("adaptive_document_agent.agent.exhibit_purposes.recover_resource_use", side_effect=AssertionError):
        native = compile_exhibit(response.pages[0], ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)
    assert old.record()["declaration"] == original == snapshot
    assert native.record()["declaration"] == wire
    assert len(gateway.client.calls) == 1
    a, = native.objectives
    use = a.resource_use
    assert a.role == Role.OBJECTIVE and a.relation == "resource_use"
    assert a.mention is native.decision.mention and a.subject == native.decision.subject
    assert a.subject[use.subject_resource.start:use.subject_resource.end] == "Available hours"
    assert use.subject_resource.start != a.mention.start
    assert use.action.text == "can support" and use.purpose.text == OBJECT
    assert use.source_resource.text == "available\nhours"
    assert use.source_term.text == native.narrative[a.start:a.end] == "expansion"
    for ref in (use.sentence, use.source_resource, use.source_purpose, use.source_term):
        assert ref.page == 5 and SOURCE[ref.start:ref.end] == ref.text
    assert old.bound_decision == native.bound_decision
    assert not errors(old) and not errors(native)


@pytest.mark.parametrize("role", ["feasibility_test", "risk_test", "decision_criterion"])
def test_explicit_use_respects_paraphrases_and_does_not_require_legacy_grammar(role):
    data = application()
    j = data["judgment"]
    j.update(role=role, subject="Available hours", wording=words(
        "Could ", "staff time", " accommodate " + OBJECT + "?", "paraphrase"))
    j["arguments"][0].update(action="accommodate")
    facts = build(data, PAGES)
    a, = facts.objectives
    assert (a.scope, a.subject, a.mention.text) == (role, "Available hours", "staff time")
    assert not errors(facts)


def test_native_use_keeps_independent_unicode_positions_without_english_keywords():
    data = application()
    j = data["judgment"]
    j.update(subject="社区服务可用工时", wording=words("现有", "人手", "能否承担场馆扩建的工作？", "paraphrase"))
    j["arguments"][0].update(source_resource="可用工时", source_purpose="场馆扩建计划",
                             action="能否承担", purpose="场馆扩建的工作", term="扩建")
    source = "场馆扩建计划需要可用工时。"
    facts = build(data, [dict(page=5, text=source), PAGES[1]])
    arg, = facts.objectives
    proof = arg.resource_use
    assert (proof.subject_resource.text, arg.mention.text) == ("可用工时", "人手")
    assert source[proof.source_term.start:proof.source_term.end] == facts.narrative[arg.start:arg.end] == "扩建"
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative.replace("扩建", "xx")


def test_an_unbound_measurement_cannot_inherit_an_identical_activity_term_from_the_source():
    data = application(explicit=False)
    data["judgment"].update(subject="Available hours", wording=words("", "Available hours", " expansion."))
    facts = build(data, PAGES)
    assert not facts.objectives
    issue, = errors(facts)
    assert issue.code == "directional_contradiction" and issue.offending_direction == "expansion"


def test_each_coordinated_activity_has_its_own_proof_and_local_occurrence():
    pages = [*PAGES, dict(page=7, text="Recovery initiatives also need available hours.")]
    data = application()
    j = data["judgment"]
    phrase = "service expansion and recovery projects"
    j.update(subject="Available hours", passages=["p5.1", "p7.1"],
             wording=words("Can ", "available hours", " cover " + phrase + "?"))
    arg = j["arguments"][0]
    arg.update(action="cover", purpose=phrase)
    j["arguments"].append(dict(arg, passage="p7.1", source_purpose="recovery initiatives", term="recovery"))
    facts = build(data, pages)
    assert [(a.text, a.resource_use.source_term.page) for a in facts.objectives] == [
        ("expansion", 5), ("recovery", 7)]
    assert not errors(facts)
    j["arguments"][1]["passage"] = "p5.1"
    with pytest.raises(ValueError):
        build(data, pages)


@pytest.mark.parametrize("change", [
    lambda a: a.update(passage="p6.1"),
    lambda a: a.update(role="proposed_activity"),
    lambda a: a.update(source_resource="extra staff"),
    lambda a: a.update(source_purpose="expansion"),
    lambda a: a.update(source_purpose="service improvement plans"),
    lambda a: a.update(source_purpose="service expansion plans require available hours"),
    lambda a: a.update(purpose="service expansion projects"),
    lambda a: a.update(purpose="training and service expansion"),
    lambda a: a.update(term="expan"),
    lambda a: a.update(term="training"),
    lambda a: a.update(action="extra staff"),
    lambda a: a.update(start=0),
    lambda a: a.pop("action"),
    lambda a: a.pop("source_resource"),
])
def test_malformed_or_unsupported_explicit_edge_is_never_recovered(change):
    data = application()
    change(data["judgment"]["arguments"][0])
    with pytest.raises(ValueError):
        build(data, PAGES)


@pytest.mark.parametrize("text", [
    "Service expansion plans require new equipment. Available hours remain limited.",
    "Service expansion plans require staff.",
    "Available hours are limited.",
    "Service expansion plans require available hours. Service expansion plans need available hours.",
    "Service expansion plans require available hours and more available hours.",
])
def test_missing_or_ambiguous_source_relation_does_not_remove_a_trend(text):
    pages = [dict(page=5, text=text), PAGES[1]]
    with pytest.raises(ValueError):
        build(application(), pages)
    facts = build(application(explicit=False), pages)
    assert not facts.objectives
    assert any(i.offending_direction == "expansion" for i in errors(facts))


@pytest.mark.parametrize("change", [
    lambda j: j.update(subject="Available hours"),
    lambda j: j.update(subject="Extra staff for " + OBJECT),
    lambda j: j.update(role="risk_test"),
    lambda j: j["wording"].update(link="reference"),
    lambda j: j["wording"].update(after=" can support facility expansion projects."),
    lambda j: j["wording"].update(after=" can support " + OBJECT + " in FY2021."),
])
def test_incomplete_legacy_subject_or_different_role_does_not_authorize_a_use(change):
    data = application(explicit=False)
    change(data["judgment"])
    facts = build(data, PAGES)
    assert not facts.objectives
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative


@pytest.mark.parametrize("prefix", ["Last year ", "Previously reported ", "In FY2021 ", "For 25 sites ",
                                    "For twelve sites ", "The result rose. "])
def test_dated_historical_or_quantitative_tests_remain_outside_use_binding(prefix):
    data = application()
    data["judgment"]["wording"]["before"] = prefix
    with pytest.raises(ValueError):
        build(data, PAGES)


def test_other_resources_can_share_action_but_measured_subject_cannot_become_its_object():
    data = application()
    other = [_observation("Extra staff", "FY2019", 30), _observation("Extra staff", "FY2020", 20)]
    assert not errors(build(data, PAGES), ROWS + other)
    measured = [_observation("Service", "FY2019", 45), _observation("Service", "FY2020", 10)]
    for explicit in (True, False):
        facts = build(application(explicit=explicit), PAGES)
        issues = errors(facts, ROWS + measured)
        assert any(i.code == "direction_scope_ambiguous" and i.claim_start == facts.objectives[0].start
                   for i in issues)
    data["judgment"]["subject"] = "Unrelated work"
    with pytest.raises(ValueError, match="semantic subject"):
        build(data, PAGES)
    data["judgment"].update(subject="Extra staff for training", wording=words(
        "Test whether ", "available hours", " can support " + OBJECT + ".", "paraphrase"))
    data["judgment"]["arguments"][0].update(source_resource="extra staff")
    assert any(i.code == "direction_scope_ambiguous" for i in errors(build(data, PAGES), ROWS + other))


def test_other_occurrences_and_independent_trends_keep_their_original_position():
    data = application()
    data["qualification"].update(wording=words("", "Site coverage", " after expansion is uncertain."))
    facts = build(data, PAGES)
    measured = "Available hours increased from FY2019 to FY2020."
    body = facts.narrative + " " + measured + " Available hours expansion."
    assert facts.bound_decision.direction_view(body) == body.replace("expansion", "xxxxxxxxx", 1)
    issues = errors(facts, title=measured, message=body, bullets=[body,measured])
    assert {(i.target_component, i.bullet_index) for i in issues if i.offending_direction == "increased"} == {
        ("message",None), ("bullet",0), ("bullet",1), ("title",None)}
    assert {i.claim_start for i in issues if i.offending_direction == "expansion"} == {
        facts.narrative.rindex("expansion"), body.rindex("expansion")}
    edited = body.replace("training", "maintenance")
    assert facts.bound_decision.direction_view(edited) == edited


@pytest.mark.parametrize("name", ["subject_resource", "action", "purpose", "sentence", "source_resource",
                                  "source_purpose", "source_term"])
def test_stale_relationship_is_rejected_both_in_memory_and_on_reopen(name):
    facts = build(application(), PAGES)
    a, = facts.objectives
    use = a.resource_use
    invalid = replace(use, **{name:replace(getattr(use, name), start=1)})
    bound = replace(facts.bound_decision, arguments=(replace(a, resource_use=invalid),))
    with pytest.raises(ValueError):
        bound.direction_view(facts.narrative)
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=[])
    selection = NS(decisions=[NS(insight_id="i", reason=facts.decision.text, page=page)])
    assert restored_decisions(selection, record, dict(source_pages=PAGES))["i"] == facts.bound_decision
    record["fact_bindings"]["i"]["objectives"][0]["resource_use"][name]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection, record, dict(source_pages=PAGES))


def test_matching_visible_resource_alone_does_not_prove_another_semantic_subject():
    data = application()
    for subject in ("Other work", "Available hours as a share of available hours", "Extra staff"):
        data["judgment"].update(subject=subject)
        with pytest.raises(ValueError, match="semantic subject"):
            build(data, PAGES)
    data["judgment"].update(subject="Available hours and extra staff")
    data["judgment"]["arguments"][0]["source_resource"] = "extra staff"
    with pytest.raises(ValueError, match="resource subject"):
        build(data, PAGES)
