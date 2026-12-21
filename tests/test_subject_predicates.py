"""Decision predicates share one subject, not each other's role or evidence."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_interpretation import write_selected_exhibits
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.services.claim_facts import Role
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from tests.test_exhibit_declarations import example, words, parse, OPTIONS, ENDPOINTS, ROWS
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_topic_coverage_review import _observation


PAGES = [
    dict(page=2, text="The site faces growing demand for training."),
    dict(page=3, text="The site may face delays during service expansion."),
    dict(page=4, text="The report covers existing locations."),
]


def linked(term, role="intended_outcome", passage="p2.1", context=None):
    return dict(owner="judgment", predicate=context or term, term=term, role=role, passage=passage)


def sample(legacy=False):
    data = example()
    args = [linked("rise"), linked("declining", "hypothetical_input")]
    if legacy:
        for a in args:
            del a["predicate"], a["owner"]
            a["phrase"] = "available hours " + a["term"]
    data["judgment"].update(subject="Available hours", passages=["p2.1", "p3.1"],
        wording=words("Can ", "available hours", " rise at busy sites without declining at other sites?"),
        arguments=args)
    data["qualification"].update(subject="Site coverage", modifiers=[], passages=["p4.1"],
        wording=words("", "Site coverage", " is limited to existing locations."))
    data["drivers"] = []
    return data


def build(data, pages=PAGES):
    return compile_exhibit(parse(data), ExhibitPassages(pages), OPTIONS, ENDPOINTS)


def errors(facts, rows=ROWS, **changes):
    slide = PresentationSlide(id="demo", slide_type="analysis", title="Staffing",
        message=facts.narrative, observation_ids=[o.id for o in rows]).model_copy(update=changes)
    return ClaimValidator().validate_slide(slide, rows, judgment=facts.bound_decision)


def test_same_graph_from_distinct_wire_formats_and_no_reconstructed_text():
    current, previous = sample(), sample(True)
    frozen = deepcopy(previous)
    facts = build(current)
    old = build(previous)
    assert previous == frozen == old.record()["declaration"]
    assert facts.bound_decision == old.bound_decision
    assert facts.decision.text.count("available hours") == 1
    assert "available hours declining" not in facts.narrative
    view = facts.bound_decision.direction_view(facts.narrative)
    assert [a.relation for a in facts.objectives] == ["intended_outcome", "hypothetical_input"]
    expected = facts.narrative
    for a in facts.objectives:
        assert a.role == Role.OBJECTIVE and a.subject == facts.decision.subject
        assert a.mention is facts.decision.mention
        assert a.predicate.text == facts.narrative[a.start:a.end] == a.text
        assert a.evidence == facts.decision.evidence[:1]
        expected = expected[:a.start] + "x"*len(a.text) + expected[a.end:]
    assert view == expected and not errors(facts) and not errors(old)


def test_wire_format_and_explicit_predicates_have_independent_passages():
    data = sample()
    data["judgment"]["arguments"][1]["passage"] = "p3.1"
    gateway = strict_gateway(dict(f1=data))
    response = write_selected_exhibits(gateway, [], ["f1"], {}, catalog={"f1":dict(rows=[],driver_periods=OPTIONS)})
    item, = response.pages
    assert item.declaration.model_dump() == data and len(gateway.client.calls)==1
    facts = compile_exhibit(item, ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)
    assert [a.evidence[0].page for a in facts.objectives] == [2, 3]
    schema = declared_schema("f1", OPTIONS).model_json_schema()["$defs"]
    pred = schema["SubjectPredicate"]
    assert pred["additionalProperties"] is False
    assert set(pred["required"]) == {"predicate","owner","term","passage","role"}
    assert {r["$ref"] for r in schema["DecisionTest"]["properties"]["arguments"]["items"]["anyOf"]} == {
        "#/$defs/SubjectPredicate", "#/$defs/Argument", "#/$defs/ResourceUse"}
    use = schema["ResourceUse"]
    assert use["additionalProperties"] is False
    assert set(use["required"]) == {
        "role", "passage", "source_resource", "source_purpose", "action", "purpose", "term"}


@pytest.mark.parametrize("legacy", [False, True])
def test_three_predicates_out_of_order_keep_exact_positions(legacy):
    data = sample(legacy)
    j = data["judgment"]
    j["wording"]["after"] = " rise at home, stabilize abroad and avoid declining elsewhere?"
    j["arguments"].append(dict(phrase="available hours stabilize", term="stabilize",
        role="proposed_activity",passage="p2.1") if legacy else linked("stabilize","proposed_activity"))
    j["arguments"].reverse()
    facts = build(data)
    assert [f.text for f in facts.objectives] == ["stabilize","declining","rise"]
    assert all(f.mention == facts.decision.mention and f.start == facts.narrative.index(f.text)
               for f in facts.objectives)
    assert not errors(facts)


def test_repeated_term_resolves_by_local_predicate_with_distinct_evidence():
    data = sample()
    j = data["judgment"]
    j.update(subject="Staff time", wording=words("Could ", "available hours",
        " rise on weekdays while continuing to rise on weekends?", "paraphrase"),
        arguments=[linked("rise", context="rise on weekdays"),
                   linked("rise", "hypothetical_input", "p3.1", "rise on weekends")])
    facts = build(data)
    a,b = facts.objectives
    assert a.subject == b.subject == "Staff time" and a.mention.text == b.mention.text == "available hours"
    assert a.start == facts.narrative.index("rise") and b.start == facts.narrative.rindex("rise")
    assert a.evidence != b.evidence and not errors(facts)
    j["arguments"][1]["predicate"] = "rise"
    with pytest.raises(ValueError, match="unique"):
        build(data)


def test_non_english_mention_and_predicates_preserve_original_unicode_offsets():
    data = sample()
    data["judgment"].update(subject="服务时长", wording=words("能否让", "可用工时",
        "在工作日增加，同时在周末保持稳定？", "paraphrase"),
        arguments=[linked("增加"),linked("保持",context="保持稳定")])
    facts = build(data)
    assert facts.objectives[1].subject == "服务时长"
    assert facts.objectives[1].mention.text == "可用工时"
    assert facts.bound_decision.direction_view(facts.narrative).startswith("能否让可用工时在工作日xx，同时在周末xx稳定？")


@pytest.mark.parametrize("mutate", [
    lambda j: j["arguments"][1].update(owner="qualification"),
    lambda j: j["arguments"][1].update(owner="self"),
    lambda j: j["arguments"][1].update(passage="p4.1"),
    lambda j: j["arguments"][1].update(phrase="available hours declining"),
    lambda j: j["arguments"][1].update(term="decline"),
    lambda j: j["arguments"][1].update(predicate="declin", term="declin"),
    lambda j: j["arguments"][1].update(predicate="falling"),
    lambda j: j["arguments"][1].update(predicate="available hours declining"),
    lambda j: j["arguments"][1].update(predicate="rise",term="rise"),
    lambda j: j["arguments"][1].update(predicate="hours",term="hours"),
    lambda j: j["arguments"][1].update(predicate="existing locations",term="existing"),
    lambda j: j["arguments"][1].update(role="historical_result"),
    lambda j: j["arguments"][1].update(start=10,end=21),
    lambda j: j["wording"].update(after=" rise? Is capacity declining?"),
    lambda j: j["wording"].update(after=" rise year-on-year without declining?"),
    lambda j: j["wording"].update(after=" rise by 12% without declining?"),
    lambda j: j["wording"].update(after=" rise by ten percent without declining?"),
])
def test_explicit_predicate_cannot_fall_back_to_another_word_or_field(mutate):
    data = sample()
    mutate(data["judgment"])
    with pytest.raises(ValueError):
        build(data)


@pytest.mark.parametrize("mutate", [
    lambda j: j["arguments"].pop(0),
    lambda j: j["arguments"][1].update(phrase="other hours declining"),
    lambda j: j["arguments"][1].update(phrase="hours declining"),
    lambda j: j["arguments"][0].update(phrase="rise at busy sites"),
    lambda j: j["arguments"][1].update(passage="p3.1"),
    lambda j: j["arguments"][1].update(term="decline"),
    lambda j: j["wording"].update(after=" rise without available hours also declining?"),
    lambda j: j["wording"].update(after=" rise without declining and declining again?"),
    lambda j: j["wording"].update(after=" rise without declining further?", before="Despite declining, can "),
    lambda j: j["wording"].update(after=" rise without declining?", before="When declining, can "),
    lambda j: j["wording"].update(after=" rise after shifts decline without declining elsewhere?") or
              j["arguments"].append(dict(phrase="shifts decline",term="decline",role="hypothetical_input",passage="p2.1")),
])
def test_legacy_recovery_needs_an_independently_bound_pair_and_unique_shared_owner(mutate):
    data = sample(True)
    mutate(data["judgment"])
    with pytest.raises(ValueError):
        build(data)


@pytest.mark.parametrize("legacy", [True, False])
def test_another_displayed_measure_cannot_be_hidden_as_a_shared_predicate(legacy):
    rows = ROWS + [_observation("Overtime costs", "FY2019", 10), _observation("Overtime costs", "FY2020", 20)]
    data = sample(legacy)
    j = data["judgment"]
    j["wording"]["after"] = " rise while overtime costs are declining?"
    facts = build(data)
    problem, = errors(facts, rows)
    assert problem.claim_start == facts.decision.text.index("declining")
    assert problem.code == "direction_scope_ambiguous"
    j["arguments"][1] = dict(phrase="overtime costs are declining", term="declining",
                             role="hypothetical_input",passage="p3.1")
    assert not errors(build(data), rows)


def test_decision_cannot_hide_a_repeated_change_elsewhere_or_its_own_other_predicate():
    data = sample()
    j = data["judgment"]
    j["wording"]["after"] = " rise at some sites and rise at others?"
    j["arguments"] = [linked("rise",context="rise at some sites")]
    facts = build(data)
    view = facts.bound_decision.direction_view(facts.narrative)
    assert view.count("rise") == 1 and view.index("rise") == facts.decision.text.rindex("rise")
    measured = "Available hours increased from FY2019 to FY2020."
    body = facts.narrative + " " + measured
    failures = errors(facts, title=measured, message=body, bullets=[body,measured])
    assert {(i.target_component,i.bullet_index) for i in failures if i.offending_direction=="increased"} == {
        ("message",None),("bullet",0),("bullet",1),("title",None)}
    assert facts.bound_decision.direction_view(body).endswith(measured)
    edited = body.replace("hours", "slots")
    assert facts.bound_decision.direction_view(edited) == edited


@pytest.mark.parametrize("change", [
    lambda a: a.update(subject="Other subject"),
    lambda a: a["mention"].update(start=0),
    lambda a: a["predicate"].update(end=1),
    lambda a: a["predicate"].update(text="other"),
    lambda a: a.update(relation="proposed_activity"),
    lambda a: a["evidence"][0].update(page=3),
    lambda a: a.update(start=3),
    lambda a: a.pop("predicate"),
])
def test_reopen_rebinds_each_owner_and_predicate_from_current_quotation(change):
    data = sample()
    facts = build(data)
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=[])
    selection = NS(decisions=[NS(insight_id="i", reason=facts.decision.text, page=page)])
    assert restored_decisions(selection,record,dict(source_pages=PAGES))["i"] == facts.bound_decision
    change(record["fact_bindings"]["i"]["objectives"][1])
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection,record,dict(source_pages=PAGES))


@pytest.mark.parametrize("change", [
    lambda a,f: replace(a, subject="Unknown"),
    lambda a,f: replace(a, evidence=f.limitation.evidence),
    lambda a,f: replace(a, mention=f.limitation.mention),
    lambda a,f: replace(a, relation="measured"),
    lambda a,f: replace(a, predicate=replace(a.predicate, start=0)),
    lambda a,f: replace(a, predicate=None),
    lambda a,f: replace(a, start=a.start-1),
])
def test_stale_in_memory_binding_cannot_mask_direction(change):
    facts = build(sample())
    bound = facts.bound_decision
    a,b = facts.objectives
    altered = replace(bound, arguments=(a,change(b,facts)))
    with pytest.raises(ValueError):
        altered.direction_view(facts.narrative)


def test_proof_for_a_condition_is_owned_by_its_specific_predicate():
    from adaptive_document_agent.services.source_condition_facts import hypothetical_event
    data = sample()
    j = data["judgment"]
    j["wording"]["after"] = " rise at busy sites without declining during service expansion?"
    j["arguments"][0].update(passage="p3.1", role="hypothetical_input")
    def check():
        facts = build(data)
        start = facts.narrative.index("expansion")
        return hypothetical_event(facts.decision, facts.objectives, start, start+len("expansion"))
    assert not check()
    j["arguments"][1]["passage"] = "p3.1"
    assert check().page == 3
    j["arguments"][1]["role"] = "intended_outcome"
    assert not check()


def retained_caption(monkeypatch):
    from adaptive_document_agent.agent import retained_analysis
    from adaptive_document_agent.agent.retained_analysis import RetainedAnalysisSelection
    from adaptive_document_agent.models import DocumentProfile, DocumentPage
    facts = build(sample())
    ids = [o.id for o in ROWS]
    message = facts.narrative + " Available hours decreased from FY2019 to FY2020."
    page = dict(title="Available hours", message=message, context_evidence=facts.proofs,
                source_context=[],companion_ids=[])
    selection = RetainedAnalysisSelection(decisions=[
        dict(insight_id="i",decision="include",reason=facts.decision.text,page=page)],ordered_insight_ids=["i"])
    context = dict(source_pages=PAGES,source_rows=[dict(id=o.id,table_id=o.effective_table_id) for o in ROWS])
    record = dict(source_authoring=True,chart_interpretation=True,selection=selection.model_dump(mode="json"),
                  input_fingerprint=retained_analysis.fingerprint(context),driver_periods={"i":OPTIONS},
                  fact_bindings={"i":json.loads(json.dumps(facts.record()))})
    result = NS(document=NS(page_count=6,pages=[DocumentPage(page_number=p["page"],text=p["text"]) for p in PAGES]),
        profile=DocumentProfile(),observations=ROWS,analysis_results=[],validation_warnings=[NS(code="test")])
    monkeypatch.setattr(retained_analysis, "selected_record", lambda _: record)
    monkeypatch.setattr(retained_analysis, "selection_context", lambda _: context)
    monkeypatch.setattr(retained_analysis, "findings",
                        lambda *_args,**_kwargs: {"i":(NS(id="i"),set(ids),None)})
    slide = PresentationSlide(id="demo",slide_type="analysis",title="Available hours",message=message,
        insight_ids=["i"],observation_ids=ids)
    return result, slide, facts


@pytest.mark.parametrize("revision", ["substitute", "omit"])
def test_changed_display_does_not_invalidate_the_correct_subject_or_approve_other_copy(monkeypatch, revision):
    from adaptive_document_agent.agent.retained_page_sources import bound_authored_context
    result, slide, facts = retained_caption(monkeypatch)
    plan = NS(slides=[slide])
    validator = ClaimValidator(result=result)
    assert not validator.validate_plan(plan, ROWS)
    assert bound_authored_context(result,plan)["demo"].judgment == facts.bound_decision
    slide.message = (slide.message.replace("decreased","changed") if revision=="substitute" else facts.narrative)
    assert not bound_authored_context(result,plan)
    for errors in [validator.validate_plan(plan, ROWS),validator.validate_slide(slide, ROWS, judgment=facts.bound_decision)]:
        problem, = errors
        assert problem.code == "display_caption_mismatch" and problem.claim_start >= len(facts.narrative)
        if revision=="substitute":
            assert slide.message[problem.claim_start:problem.claim_end] == "changed"


@pytest.mark.parametrize("change", ["subject", "ids", "title"])
def test_different_rows_or_narrative_do_not_inherit_even_partial_authority(monkeypatch,change):
    from adaptive_document_agent.agent.retained_page_sources import bound_authored_context
    result, slide, facts = retained_caption(monkeypatch)
    slide.message = slide.message.replace("decreased","changed")
    if change=="subject":
        slide.message = slide.message.replace("available hours","staff costs")
    elif change=="ids":
        slide.observation_ids = slide.observation_ids[:1]
    else:
        slide.title="Other metric"
    changed = {}
    assert not bound_authored_context(result,NS(slides=[slide]),caption_mismatches=changed)
    assert not changed
