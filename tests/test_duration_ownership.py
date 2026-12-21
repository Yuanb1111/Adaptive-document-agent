"""An aspect names a condition. Its qualifying population has separate coordinates."""
from dataclasses import replace
from types import SimpleNamespace as NS
import json

import pytest

from adaptive_document_agent.agent.exhibit_declarations import restored_decisions, ScopedDurationLimit
from adaptive_document_agent.agent.exhibit_restatements import bind_display_copy
from adaptive_document_agent.agent.retained_page_sources import BoundAuthoredContext, bound_message_horizons
from adaptive_document_agent.services.qualification_terms import numeric_view
from tests.test_qualification_terms import compile_terms, draft, DISPLAY, PAGES, OPTIONS


LIMIT = "access terms of up to 6 hours"
GRANT = "We offer our members " + LIMIT + "."
LINK = "Bookings remain within the access terms offered to our members."
PROOF = GRANT + " " + LINK
BODY = "Visit length, with " + LIMIT + ", cannot be inferred from reservations."


def scoped(*, current=True, body=BODY, phrase=LIMIT):
    data = draft(body, phrase, phrase=phrase)
    q = data["qualification"]
    q.update(subject="Bookings visit length",role="scope_limit")
    q["wording"]["link"] = "aspect"
    if current:
        q["wording"] = dict(body=body,mention=phrase,link="aspect")
        q["modifiers"][0].update(source_subject="Bookings",source_recipient="our members")
    return data


@pytest.mark.parametrize("current", [True, False])
@pytest.mark.parametrize("source", [PROOF, PROOF.replace("members access", "members\naccess"),
    "Record of conditions. " + PROOF.replace("access terms", "access\nterms")])
def test_claim_source_and_recipient_remain_distinct_after_reopening(source,current):
    data = scoped(current=current)
    item, facts = compile_terms(data,source)
    assert isinstance(item.declaration.qualification.modifiers[0], ScopedDurationLimit) == current
    assert facts.record()["declaration"] == data
    assert facts.bound_decision == compile_terms(scoped(current=not current),source)[1].bound_decision
    limit, = facts.qualification_limits
    edge = limit.duration
    assert edge.passage == "p7.1" and edge.qualification_role == "scope_limit"
    assert edge.subject_name.text == edge.source_subject.text == "Bookings"
    assert edge.source_recipient.text == edge.repeated_recipient.text == "our members"
    assert " ".join(edge.source_condition.text.split()) == limit.predicate.text == limit.mention.text == LIMIT
    assert (limit.relation, limit.text, limit.scope) == ("<=", "6", "hour")
    assert limit.text == edge.source_count.text == BODY[limit.start:limit.end]
    for ref in (edge.source_recipient,edge.source_condition,edge.source_count,edge.source_subject,
                edge.repeated_name,edge.repeated_recipient):
        assert ref.page == 7 and source[ref.start:ref.end] == ref.text
    view = DISPLAY.bind(item, [], facts)
    assert not view.problems and view.evidence[0]["binding"] == limit.record()
    check_saved(facts,source)


def check_saved(facts,source,change=None):
    saved = json.loads(json.dumps(dict(fact_bindings={"x":facts.record()},driver_periods={"x":OPTIONS})))
    page = NS(message=facts.narrative,all_context_evidence=facts.proofs,source_context=facts.drivers)
    selection = NS(decisions=[NS(reason=facts.decision.text,page=page,insight_id="x")])
    context = dict(source_pages=[*PAGES,dict(page=7,text=source)])
    assert restored_decisions(selection,saved,context)["x"] == facts.bound_decision
    if change:
        change(saved["fact_bindings"]["x"])
        with pytest.raises(ValueError):
            restored_decisions(selection,saved,context)


def test_one_statement_can_contain_both_participants_and_a_named_condition():
    proof = "Bookings give our members " + LIMIT + "."
    item, facts = compile_terms(scoped(),proof)
    edge = facts.qualification_limits[0].duration
    assert edge.source_subject.text == "Bookings" and edge.repeated_recipient is None
    assert edge.source_condition.text == LIMIT and not DISPLAY.bind(item,[],facts).problems
    with pytest.raises(ValueError):
        compile_terms(scoped(),proof.replace("Bookings", "Invoices"))


def test_narrower_recipient_cannot_be_lost_or_shortened_in_the_declaration():
    source = PROOF.replace("our members", "our visiting members")
    for recipient in ("visiting members", "our visiting members"):
        data = scoped()
        data["qualification"]["modifiers"][0]["source_recipient"] = recipient
        with pytest.raises(ValueError):
            compile_terms(data, source)
    data["qualification"]["wording"]["body"] = BODY.replace("Visit length", "Visit length for visiting members")
    item, facts = compile_terms(data, source)
    assert not DISPLAY.bind(item, [], facts).problems


@pytest.mark.parametrize("source", [
    GRANT, LINK + " " + GRANT, PROOF + " " + PROOF,
    GRANT + " More details follow. " + LINK,
    GRANT + " " + LINK.replace("Bookings", "Renewals"),
    GRANT + " " + LINK.replace("access terms", "return terms"),
    GRANT + " " + LINK.replace("our members", "our guests"),
    GRANT + " " + LINK.replace("our members", "our new members"),
    GRANT + " " + LINK.replace("remain", "do not remain"),
    GRANT + " " + LINK.replace("Bookings", "Bookings and other Bookings"),
    GRANT + " " + LINK.replace("access terms", "access terms and extra access terms"),
    GRANT + " " + LINK.replace("Bookings remain", "Bookings ended. Renewals remain"),
    PROOF.replace("offer", "do not offer"), PROOF.replace("offer our", "offer only our"),
    PROOF.replace("members access", "members temporary access"),
    PROOF.replace("our members", "our new members"),
    PROOF.replace("6 hours", "6 hours for adults"), PROOF.replace("6 hours", "6 hours or more"),
    PROOF.replace("up to", "at least"), PROOF.replace("6 hours", "6 weeks"),
    PROOF.replace("6 hours", "7 hours"), PROOF.replace("6 hours", "3 to 6 hours"),
    PROOF.replace("6 hours", "6 hours to 8 hours"),
])
def test_no_implicit_scope_transfer_across_different_terms_owners_or_clauses(source):
    for current in (True,False):
        with pytest.raises(ValueError,match="duration limit"):
            compile_terms(scoped(current=current),source)


@pytest.mark.parametrize("key,value", [
    ("source_subject", "Another subject"), ("source_subject","Visit length"),
    ("source_recipient","our visitors"), ("source_recipient","members"),
    ("source_recipient","offer our members"), ("passage","p5.1"), ("phrase","6 hours"),
    ("phrase", "access terms of at least 6 hours")])
def test_explicit_bad_binding_cannot_silently_use_the_legacy_route(key,value):
    data = scoped()
    data["qualification"]["modifiers"][0][key] = value
    with pytest.raises(ValueError):
        compile_terms(data,PROOF)


def test_visible_condition_alone_does_not_license_any_semantic_subject_or_undisclosed_qualifier():
    for current in (True,False):
        for subject in ("Orders visit length","Priority bookings visit length","Bookings for adults"):
            data = scoped(current=current)
            data["qualification"]["subject"] = subject
            with pytest.raises(ValueError):
                compile_terms(data,PROOF)
    data = scoped()
    data["qualification"]["wording"]["link"] = "name"
    with pytest.raises(ValueError):
        compile_terms(data,PROOF)
    for k in ("source_subject","source_recipient"):
        changed = scoped()
        changed["qualification"]["modifiers"][0].pop(k)
        with pytest.raises(ValueError):
            compile_terms(changed,PROOF)


def test_only_the_anchored_count_is_excluded_and_no_new_search_can_reassign_it(monkeypatch):
    from adaptive_document_agent.services import qualification_terms
    item, facts = compile_terms(scoped(),PROOF)
    bound = facts.bound_decision
    monkeypatch.setattr(qualification_terms,"_candidates",lambda *args:pytest.fail("searched for new proof"))
    whole = facts.narrative + " There are 6 visits."
    view = numeric_view(whole,bound)
    assert view == whole.replace("6","x",1) and view.endswith("6 visits.")
    context = BoundAuthoredContext(whole,[],[PROOF],bound)
    plan = NS(slides=[NS(id="one",message=whole),NS(id="two",message=whole)])
    assert bound_message_horizons(plan,{"one":context}) == {"one":view}
    assert bind_display_copy(dict(judgment=BODY,qualification=BODY),[],narrative=bound).problems
    assert not DISPLAY.bind(item,[],facts).problems
    with pytest.raises(ValueError):
        numeric_view(whole.replace("6","7",1),bound)


@pytest.mark.parametrize("key", ["subject_name","source_recipient","source_condition","source_count",
                                 "source_subject","repeated_name","repeated_recipient"])
def test_changed_offsets_do_not_survive_validation_or_publication(key):
    item, facts = compile_terms(scoped(),PROOF)
    bound = facts.bound_decision
    term, = bound.limits
    edge = term.duration
    ref = getattr(edge,key)
    wrong = replace(edge, **{key:replace(ref,start=ref.start+1)})
    with pytest.raises(ValueError):
        numeric_view(facts.narrative,replace(bound,limits=(replace(term,duration=wrong),)))
    def tamper(saved):
        saved["qualification_limits"][0]["duration"][key]["start"] += 1
    check_saved(facts,PROOF,tamper)


@pytest.mark.parametrize("mutate", [
    lambda f: replace(f, duration=replace(f.duration,passage="p6.1")),
    lambda f: replace(f, duration=replace(f.duration,qualification_role="source_condition")),
    lambda f: replace(f, duration=None),
    lambda f: replace(f, text="16"),
    lambda f: replace(f, subject="Different topic"),
    lambda f: replace(f, scope="year"),
    lambda f: replace(f, relation=">="),
    lambda f: replace(f, start=f.start-1),
])
def test_stale_passage_role_number_or_unit_is_never_accepted(mutate):
    _, facts = compile_terms(scoped(),PROOF)
    bound = facts.bound_decision
    with pytest.raises(ValueError):
        numeric_view(facts.narrative,replace(bound,limits=(mutate(bound.limits[0]),)))


def test_passage_index_is_rebuilt_from_the_statement_on_every_reload():
    _, facts = compile_terms(scoped(),PROOF)
    assert "passage_ids" not in facts.record()["qualification"]
    assert facts.limitation.passage_ids == ("p7.1",)
    check_saved(facts,PROOF)
    bound = facts.bound_decision
    wrong = replace(facts.limitation, passage_ids=("p5.1",))
    with pytest.raises(ValueError):
        numeric_view(facts.narrative,replace(bound,statements=(facts.decision,wrong)))
