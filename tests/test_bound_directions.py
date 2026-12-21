"""Trend checks use declared subjects, original field evidence and exact occurrences."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.retained_page_sources import BoundAuthoredContext
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.validation.bound_directions import direction_owners, narrative_clauses
from adaptive_document_agent.validation.claim_validator import ClaimValidator, split_into_clauses
from adaptive_document_agent.validation.presentation_direction_evidence import validate_displayed_claims
from tests.test_exhibit_declarations import ROWS, ENDPOINTS, OPTIONS, example, parse, words
from tests.test_topic_coverage_review import _observation


def authored(*, subject="Demand risk", mention="new enrolments and membership growth",
             before="The review cites ", after=" as risks.", link="name", role="scope_limit",
             proof="Staffing plans reflect enrolments and membership growth at regional sites.",
             question="Can ", focus="available hours", tail=" support the program?"):
    data = example()
    data["judgment"].update(subject="Available hours", wording=words(question, focus, tail), arguments=[])
    data["qualification"].update(subject=subject, wording=words(before, mention, after, link),
                                 role=role, modifiers=[])
    data["drivers"] = []
    pages = [dict(page=5, text="Available hours depend on membership growth."),
             dict(page=6, text=proof)]
    facts = compile_exhibit(parse(data), ExhibitPassages(pages), OPTIONS, ENDPOINTS)
    return facts, pages


def check(facts, rows=ROWS, *, text=None, title="Available hours", bullets=(), restored=None):
    slide = PresentationSlide(id="i", slide_type="analysis", title=title,
        message=facts.narrative if text is None else text, bullets=list(bullets),
        observation_ids=[o.id for o in rows])
    scope = restored if restored is not None else facts.bound_decision
    return ClaimValidator().validate_slide(slide, rows, judgment=scope)


@pytest.mark.parametrize("relation", ["uncertainty", "scope_limit", "source_condition"])
@pytest.mark.parametrize("link", ["name", "paraphrase", "aspect"])
def test_cited_context_has_its_own_owner_and_quote_even_with_one_displayed_metric(relation, link):
    facts, pages = authored(role=relation, link=link)
    assert facts.bound_decision.statements == (facts.decision, facts.limitation)
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative
    assert not check(facts, bullets=[facts.narrative])
    section = list(narrative_clauses(facts.narrative, facts.bound_decision, split_into_clauses))[-1]
    i = section.text.index("growth")
    _, (claim,) = direction_owners(section, [(i, i+6, "growth")], {}, [], None)
    assert claim.owner == facts.limitation
    assert claim.proof.page == 6 and claim.proof.text == "enrolments and membership growth"
    assert pages[1]["text"][claim.proof.start:claim.proof.end] == claim.proof.text


def test_no_cross_field_borrowing_even_when_the_other_proof_contains_the_exact_phrase():
    facts, _ = authored(mention="membership growth", proof="The schedule reflects equipment growth.")
    issue, = check(facts)
    assert issue.code == "direction_scope_ambiguous"
    assert issue.claim_start == facts.narrative.index("growth")
    assert "Demand risk" in issue.message and not issue.related_ids and issue.repair_blocked_reason


@pytest.mark.parametrize("mention,source", [
    ("supply expansion", "Supply expansion could affect delivery."),
    ("rising demand", "The review cites rising demand as a concern."),
    ("participant numbers increased", "Participant numbers increased at rural sites."),
])
def test_source_directions_use_occurrences_instead_of_a_direction_word_exception(mention, source):
    facts, _ = authored(mention=mention, proof=source)
    assert not check(facts)
    assert check(facts, text=facts.narrative.replace("review", "draft"))


@pytest.mark.parametrize("phrase", ["Available hours growth", "growth in available hours"])
def test_explicit_measure_remains_numeric_even_when_exact_phrase_occurs_in_proof(phrase):
    facts, _ = authored(mention=phrase, proof=phrase + " was expected.")
    issue, = check(facts)
    assert issue.code == "directional_contradiction"
    assert issue.related_ids == [r.id for r in ROWS]


@pytest.mark.parametrize("link", ["reference", "paraphrase", "name"])
def test_semantic_measure_anchors_a_paraphrase_on_a_multiple_series_page(link):
    more = [_observation("Output", "FY2019", 130), _observation("Output", "FY2020", 620)]
    facts, _ = authored(subject="Available hours", before="The report states that ",
                        mention="this resource", after=" increased.", link=link)
    issue, = check(facts, ROWS + more)
    assert issue.code == "directional_contradiction"
    assert issue.related_ids == [o.id for o in ROWS] and issue.claim_start == facts.narrative.index("increased")


def test_measured_subject_inside_mention_is_checked_despite_independent_matching_quote():
    facts, _ = authored(subject="Available hours", mention="resource growth", link="paraphrase",
                        proof="Resource growth is a concern.")
    issue, = check(facts)
    assert issue.code == "directional_contradiction" and issue.metric_name == "available hours"


@pytest.mark.parametrize("subject,mention,expected", [
    ("Store revenue", "turnover", None),
    ("Online revenue", "turnover", "directional_contradiction"),
    ("Online revenue", "Store revenue", "direction_scope_ambiguous"),
    ("Store revenue", "Online revenue", "direction_scope_ambiguous"),
    ("turnover", "turnover", "direction_scope_ambiguous"),
])
def test_shared_name_cannot_switch_series_or_override_an_explicit_conflict(subject, mention, expected):
    rows = [_observation(name, f"FY{year}", value)
            for name, amounts in [("Store revenue", (3, 7)), ("Online revenue", (12, 6))]
            for year, value in enumerate(amounts, 2019)]
    facts, _ = authored(subject=subject, mention=mention, before="The review states that ", after=" increased.")
    issues = check(facts, rows)
    if expected is None:
        assert not issues
    else:
        issue, = issues
        assert issue.code == expected
        if expected == "directional_contradiction":
            assert issue.related_ids == [o.id for o in rows[2:]]


@pytest.mark.parametrize("after", [" of 20 percent.", " of ten percent.", " from FY2019 to FY2020."])
def test_amounts_periods_and_counts_prevent_a_source_only_reading(after):
    facts, _ = authored(after=after)
    assert check(facts)


def test_source_owner_never_leaks_to_caption_title_or_nonidentical_bullet():
    facts, _ = authored(before="Für die Straße gilt ")
    measured = "Available hours showed growth."
    body = facts.narrative + " " + measured
    issues = check(facts, text=body, title=measured, bullets=[body, measured])
    assert len(issues) == 4
    assert {(e.target_component, e.bullet_index, e.claim_start) for e in issues} == {
        ("message", None, body.rindex("growth")), ("bullet", 0, body.rindex("growth")),
        ("title", None, measured.index("growth")), ("bullet", 1, measured.index("growth"))}
    assert all(e.offending_direction == "growth" for e in issues)


def test_repeated_direction_in_same_statement_is_still_checked_on_the_measured_subject():
    facts, _ = authored(after=" as a risk and available hours showed growth.")
    issue, = check(facts)
    assert issue.code == "directional_contradiction"
    assert issue.claim_start == facts.narrative.rindex("growth")


@pytest.mark.parametrize("before,after", [
    ("", " growth is a risk."), ("", " increased."), ("Rising ", " poses a risk.")])
def test_direction_outside_mention_requires_the_entire_local_subject_to_predicate_link(before, after):
    facts, _ = authored(before=before, mention="membership", after=after, proof=before+"membership"+after)
    assert not check(facts)
    unrelated, _ = authored(before=before, mention="membership", after=after,
                            proof="Membership is capped. " + before + "capacity" + after)
    issue, = check(unrelated)
    assert issue.code == "direction_scope_ambiguous" and not issue.related_ids


def test_aspect_does_not_inherit_whole_and_quantified_unknowns_cannot_pass_on_matching_numbers():
    facts, _ = authored(subject="Available hours", mention="overtime growth", link="aspect",
                        proof="Overtime growth is a staffing risk.")
    assert not check(facts)
    other, _ = authored(before="", mention="Membership", after=" declined from FY2019 to FY2020.",
                        proof="Membership declined from FY2019 to FY2020.")
    issue, = check(other)
    assert issue.code == "direction_scope_ambiguous" and not issue.related_ids


def test_cited_predicate_does_not_authorize_a_second_predicate_in_the_same_quote():
    text = "Membership increased and available hours increased."
    facts, _ = authored(before="", mention="Membership", after=text[len("Membership"):], proof=text)
    issue, = check(facts)
    assert issue.code == "directional_contradiction"
    assert issue.claim_start == facts.narrative.rindex("increased")


def test_a_date_in_a_separate_measured_sentence_cannot_take_over_a_qualitative_mention():
    facts, _ = authored(after=" as a risk. Available hours increased from FY2019 to FY2020.")
    issue, = check(facts)
    assert issue.code == "directional_contradiction"
    assert issue.claim_start == facts.narrative.index("increased")


def test_restored_bindings_use_exact_quotes_and_coordinates_for_body_and_copy():
    facts, pages = authored()
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=[])
    selection = NS(decisions=[NS(reason=facts.decision.text, page=page, insight_id="i")])
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    def restore():
        return restored_decisions(selection, record, dict(source_pages=pages))["i"]
    restored = restore()
    assert restored == facts.bound_decision
    slide = PresentationSlide(id="i", slide_type="analysis", title="Capacity",
        message=page.message, bullets=[page.message, "Available hours increased."],
        observation_ids=[o.id for o in ROWS], bullet_observation_ids=[[o.id for o in ROWS]]*2)
    context = {"i":BoundAuthoredContext(slide.message, [], [], restored)}
    issue, = validate_displayed_claims(ClaimValidator(), slide, ROWS, NS(slides=[slide]), {},
                                       checked_context=context)
    assert issue.bullet_index == 1
    saved = record["fact_bindings"]["i"]
    saved["qualification"]["evidence"] = deepcopy(saved["judgment"]["evidence"])
    with pytest.raises(ValueError, match="Stale"):
        restore()


@pytest.mark.parametrize("change", [dict(evidence=()), dict(subject=""), dict(mention=None), dict(end=1)])
def test_incomplete_in_memory_binding_cannot_silently_suppress_a_direction(change):
    facts, _ = authored()
    broken = replace(facts.bound_decision, statements=(facts.decision, replace(facts.limitation, **change)))
    with pytest.raises(ValueError):
        check(facts, restored=broken)


@pytest.mark.parametrize("kind", ["identical", "other_rows", "two_pages", "changed", "title_only"])
def test_summary_copies_require_one_verified_message_and_the_same_rows(kind):
    facts, _ = authored()
    ids = [o.id for o in ROWS]
    other = [_observation("Output", "FY2019", 90), _observation("Output", "FY2020", 10)]
    detail = PresentationSlide(id="i", slide_type="analysis", title="Staff",
                              message=facts.narrative, observation_ids=ids)
    bullet = facts.narrative
    if kind == "title_only":
        detail.title, detail.message = bullet, "Staff"
    elif kind == "changed":
        bullet = bullet.replace("review", "committee")
    if kind == "other_rows":
        ids = [o.id for o in other]
    summary = PresentationSlide(id="s", slide_type="executive_summary", title="Summary", bullets=[bullet],
                                observation_ids=ids, bullet_observation_ids=[ids])
    plan = NS(slides=[summary, detail])
    if kind == "two_pages":
        plan.slides.append(detail.model_copy(update={"id": "other"}))
    context = {"i":BoundAuthoredContext(facts.narrative, [], [], facts.bound_decision)}
    issues = validate_displayed_claims(ClaimValidator(), summary, ROWS + other, plan, {}, checked_context=context)
    if kind == "identical":
        assert not issues
    else:
        issue, = issues
        assert issue.code == "directional_contradiction" and issue.related_ids == ids
