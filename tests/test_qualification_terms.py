"""Named terms retain their own proof without becoming chart measurements."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_exhibit_evidence import DisplayEvidence
from adaptive_document_agent.agent.chart_interpretation import chart_interpretation_selection
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_restatements import bind_display_copy
from adaptive_document_agent.agent.exhibit_wording import Wording
from adaptive_document_agent.agent.reported_source_context import qualified_source_statement
from adaptive_document_agent.agent.retained_page_sources import (
    BoundAuthoredContext, RetainedPage, bound_message_horizons, page_bindings)
from adaptive_document_agent.agent import retained_analysis
from adaptive_document_agent.models import DocumentPage, DocumentProfile
from adaptive_document_agent.services.qualification_terms import numeric_view
from tests.test_exhibit_declarations import ENDPOINTS, OPTIONS, PAGES, ROWS, example, parse, words
from tests.test_exhibit_evidence_budget import strict_gateway


DISPLAY = DisplayEvidence((), "", "")
PHRASE = "registration window of up to 21 days"
BODY = f"Members have a {PHRASE}."


def draft(body=BODY, mention="Members", *, phrase=PHRASE, passage="p7.1"):
    data = example()
    before, after = body.split(mention, 1)
    data["qualification"].update(subject="Eligibility for enrolment", passages=["p7.1"],
        wording=words(before, mention, after), role="uncertainty",
        modifiers=[] if phrase is None else [dict(role="duration_limit", phrase=phrase, passage=passage)])
    return data


def compile_terms(data, proof=BODY):
    item = parse(data)
    source = ExhibitPassages([*PAGES, dict(page=7, text=proof)])
    return item, compile_exhibit(item, source, OPTIONS, ENDPOINTS)


@pytest.mark.parametrize("term,op,count,unit", [
    (PHRASE, "<=", "21", "day"),
    ("equipment return period of at least 3 weeks", ">=", "3", "week"),
    ("support terms of less than 4 months", "<", "4", "month"),
    ("booking limit of at most 12 hours", "<=", "12", "hour"),
    ("licence term of over 2 years", ">", "2", "year"),
])
def test_term_has_local_count_owner_and_page_coordinates(term, op, count, unit):
    body = f"Members have a {term}."
    proof = "Conditions apply. " + body.replace(" of ", " of\n")
    item, facts = compile_terms(draft(body, phrase=term), proof)
    bound = facts.bound_decision
    fact, = bound.limits
    assert (fact.subject, fact.mention) == (facts.limitation.subject, facts.limitation.mention)
    assert fact.text == body[fact.start:fact.end] == count
    assert fact.predicate.text == body[fact.predicate.start:fact.predicate.end] == term
    assert (fact.relation, fact.scope) == (op, unit)
    ref, = fact.evidence
    assert ref.page == 7 and proof[ref.start:ref.end] == ref.text
    assert " ".join(ref.text.split()) == term
    display = DISPLAY.bind(item, [], facts)
    assert display.message(facts.narrative) == facts.narrative
    assert display.evidence[0]["binding"] == fact.record()
    assert body in bound.direction_view(facts.narrative)
    assert DISPLAY.bind(item, []).problems


@pytest.mark.parametrize("replacement", [
    "registration window of 21 days", "registration window of up to -21 days",
    "registration window of at least 21 days", "registration window of up to 21 weeks",
    "registration window of up to 21 days or more", "registration window of up to 21 days%",
    "registration window of up to 121 days", "registration window of up to 2.1 days",
    "registration window of 5 to 21 days", "registration window of up to 21-30 days",
    "review window of up to 21 days", "nonmember registration window of up to 21 days",
    "delay of up to 21 days", "reporting period of up to 21 days",
    "measured period of up to 21 days", "not a registration window of up to 21 days",
])
def test_same_number_is_never_permission_to_change_the_term(replacement):
    body = BODY.replace(PHRASE, replacement)
    with pytest.raises(ValueError, match="duration limit"):
        compile_terms(draft(body, phrase=replacement))
    item, facts = compile_terms(draft(body, phrase=None))
    assert not facts.qualification_limits and DISPLAY.bind(item, [], facts).problems


@pytest.mark.parametrize("proof", [
    BODY.replace("Members", "Nonmembers"), "Staff have a " + PHRASE + ". Members must register.",
    BODY.replace("Members have", "Members do not have"),
    BODY.replace("21 days", "21 days for overseas members"),
    BODY.replace("registration", "temporary registration"), BODY + " " + BODY,
    "Members have a registration window. The period is up to 21 days.",
])
def test_unrelated_subject_or_incomplete_or_ambiguous_proof_fails_closed(proof):
    with pytest.raises(ValueError, match="duration limit"):
        compile_terms(draft(), proof)


@pytest.mark.parametrize("passage", ["p5.1", "p6.1", "p99.1"])
def test_term_cannot_borrow_other_field_evidence(passage):
    data = draft(passage=passage)
    pages = [dict(page=p, text=BODY) for p in (5, 6, 7)]
    with pytest.raises(ValueError, match="duration limit"):
        compile_exhibit(parse(data), ExhibitPassages(pages), OPTIONS, ENDPOINTS)


def test_legacy_binds_only_same_recipient_action_and_linked_population():
    body = "Bookings remain within offered member access terms of up to 6 hours."
    proof = "We offer our members access terms of up to 6 hours. Bookings remain within these access terms."
    data = draft(body, "Bookings", phrase=None)
    item, facts = compile_terms(data, proof)
    assert not DISPLAY.bind(item, [], facts).problems
    limit, = facts.qualification_limits
    assert limit.evidence[0].text == proof.split(".")[0]
    typed = draft(body, "Bookings", phrase=limit.predicate.text)
    assert compile_terms(typed, proof)[1].bound_decision == facts.bound_decision
    for source in (proof.replace("members", "guests"), proof.replace("offer", "revoke"),
                   proof.replace("Bookings", "Deliveries"), proof.replace("these access terms", "capacity"),
                   proof.replace("members", "new members"), proof.replace("6 hours", "7 hours")):
        item, facts = compile_terms(data, source)
        assert DISPLAY.bind(item, [], facts).problems


def test_one_binding_never_masks_a_second_number_or_a_different_field():
    item, facts = compile_terms(draft(BODY + " Fees cost 21 dollars."))
    assert DISPLAY.bind(item, [], facts).problems
    item, facts = compile_terms(draft())
    bound = facts.bound_decision
    assert bind_display_copy(dict(judgment=BODY, qualification=BODY), [], narrative=bound).problems
    whole = facts.narrative + " Orders took 21 days."
    view = numeric_view(whole, bound)
    assert view == whole.replace("21", "xx", 1)
    plan = NS(slides=[NS(message=whole, id="a"), NS(message=whole + " Edited.", id="b")])
    context = BoundAuthoredContext(whole, [], [BODY], bound)
    assert bound_message_horizons(plan, {"a": context, "b": context}) == {"a": view}
    assert plan.slides[0].message == whole
    with pytest.raises(ValueError):
        numeric_view(whole.replace("Members", "Guests"), bound)
    with pytest.raises(ValueError):
        DISPLAY.bind(item.model_copy(update={"qualification": BODY.replace("21", "22")}), [], facts)
    with pytest.raises(ValueError):
        numeric_view(whole, replace(bound, limits=(replace(bound.limits[0], relation=">"),)))


def test_duplicate_or_partial_annotations_cannot_supply_a_binding():
    data = draft()
    data["qualification"]["modifiers"] *= 2
    with pytest.raises(ValueError):
        compile_terms(data)
    for partial in ("21", "21 days", "up to 21 days", "window of up to 21 days"):
        with pytest.raises(ValueError):
            compile_terms(draft(phrase=partial))


def test_restore_rechecks_source_page_position_and_all_saved_term_fields():
    item, facts = compile_terms(draft())
    record = json.loads(json.dumps(dict(fact_bindings={"x": facts.record()}, driver_periods={"x": OPTIONS})))
    page = RetainedPage(title="Access", message=facts.narrative, context_evidence=facts.proofs,
                        source_context=facts.drivers)
    selection = NS(decisions=[NS(page=page, reason=item.judgment, insight_id="x")])
    context = dict(source_pages=[*PAGES, dict(page=7, text=BODY)])
    assert restored_decisions(selection, record, context)["x"] == page._bound_narrative == facts.bound_decision
    assert RetainedPage.model_validate_json(page.model_dump_json())._bound_narrative is None
    for field in ("subject", "text", "start", "end", "relation", "scope", "predicate", "mention", "evidence"):
        saved = deepcopy(record)
        saved["fact_bindings"]["x"]["qualification_limits"][0].pop(field)
        with pytest.raises(ValueError):
            restored_decisions(selection, saved, context)
    context["source_pages"][-1]["text"] = BODY.replace("21", "31")
    with pytest.raises(ValueError):
        restored_decisions(selection, record, context)


def test_detached_names_never_invent_an_antecedent_or_mutate_submitted_copy():
    data = draft()
    data["qualification"]["wording"] = words(BODY, "members", "")
    driver = data["drivers"][0]
    driver["wording"] = words("reports that the schedule depends on availability.", "equipment", "")
    submitted = deepcopy(data)
    item, facts = compile_terms(data)
    assert data == submitted == facts.record()["declaration"]
    assert facts.limitation.text == BODY and facts.limitation.mention.start == 0
    assert DISPLAY.bind(item, [], facts).message(facts.narrative).endswith(BODY)
    statement = qualified_source_statement(facts.drivers[0])
    assert "(equipment), the source reports" in statement and statement.endswith("availability.")
    for raw in ("Members can contact other members.", "Nonmembers may apply."):
        projected = Wording(**words(raw, "members", "")).projected()
        assert projected.text == "members — " + raw
    for label in ("other members?", "30 days", "新成员"):
        w = Wording(**words(BODY, label, ""))
        assert w.projected() is w


def test_selection_revalidates_duration_after_serialization_and_never_admits_extra_copy(monkeypatch):
    pages = [*PAGES, dict(page=7, text=BODY)]
    doc = NS(sha256="test", pages=[DocumentPage(page_number=p["page"], text=p["text"]) for p in pages])
    insight = NS(id="sample", kind="evidence")
    result = NS(document=doc, observations=ROWS, profile=DocumentProfile(), validation_warnings=[],
                analysis_plan=[], analysis_results=[], insights=[insight])
    primary = {r.id for r in ROWS}
    monkeypatch.setattr(retained_analysis, "findings", lambda *a, **kw: {insight.id: (insight, primary, None)})
    context = dict(profile={}, selection_capacity=1, unavailable_findings=[], source_pages=pages,
        source_rows=[dict(id=r.id, table_id=r.table_id, amount_literal=r.raw_value) for r in ROWS],
        findings=[dict(insight=dict(id=insight.id, narrative="Staffing", implication=None,
                                    watch_item=None, driver=None),
                       selectable=True, observation_ids=sorted(primary))])
    plan = draft()
    def text(field):
        raw = field.pop("wording")
        return dict(body=Wording(**raw).text, mention=raw["mention"], link=raw["link"])
    wording = dict(judgment=dict(wording=text(plan["judgment"]), arguments=plan["judgment"].pop("arguments")),
                   qualification=dict(wording=text(plan["qualification"]), modifiers=plan["qualification"].pop("modifiers")),
                   driver_1=text(plan["drivers"][0]))
    plan["qualification"]["contrast"] = None
    plan["drivers"][0]["movement"] = None
    gw = strict_gateway(dict(ordered_insight_ids=["f1"], reasons={"f1": "Assess capacity."}),
                        dict(f1=plan), dict(f1=wording))
    chart_interpretation_selection(gw, result, context, {insight.id: NS(id="chart")})
    record = retained_analysis.selected_record(result)
    assert len(gw.client.calls) == 3 and record["final_presentation_approval"] is False
    selection = retained_analysis.RetainedAnalysisSelection.model_validate(record["selection"])
    page = selection.decisions[0].page

    def check():
        return page_bindings(page, insight, primary, context, result)[1]

    with pytest.raises(ValueError, match="numeric value"):
        check()
    restored_decisions(selection, record, context)
    assert BODY in check()
    page.message += " Members received 21 gifts."
    with pytest.raises(ValueError, match="numeric value"):
        check()
    page.message = page.message.replace("21 days", "31 days")
    with pytest.raises(ValueError, match="Stale qualification"):
        check()
