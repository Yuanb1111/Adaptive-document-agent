"""Keep unmeasured changes bound to a unique period-specific source sentence."""
from dataclasses import replace

import pytest

from adaptive_document_agent.services.claim_facts import Reference, Role
from adaptive_document_agent.validation.bound_directions import direction_owners, narrative_clauses
from adaptive_document_agent.validation.claim_validator import split_into_clauses
from adaptive_document_agent.validation.period_change_phrase import reported_change
from tests.test_bound_directions import authored, check


EVENT = ("service volume increased by 25% from 1,200 units for the six\nmonths ended June 30, 2018 "
         "to 1,500 units for the 6 months ended June 30, 2019")
OTHER = "Adjusted " + EVENT.replace("increased", "decreased").replace("1,500", "900")
PROOF = "Operations changed. However, our " + EVENT + ", driven by new orders. " + OTHER + "."


def example(**overrides):
    fields = dict(subject="Interim service-volume performance", mention="The interim service-volume increase",
                  before="", after=" cannot establish whether demand will persist.", link="paraphrase", proof=PROOF)
    return authored(**{**fields, **overrides})


def test_interim_change_has_a_verbatim_source_window_including_both_dates_and_values():
    facts, pages = example()
    assert not check(facts)
    section = list(narrative_clauses(facts.narrative, facts.bound_decision, split_into_clauses))[-1]
    start = section.text.index("increase")
    _, (claim,) = direction_owners(section, [(start, start+8, "increase")], {}, [], None)
    assert not claim.problem and claim.owner == facts.limitation
    assert claim.proof.page == 6 and claim.proof.text == EVENT
    assert pages[1]["text"][claim.proof.start:claim.proof.end] == EVENT


@pytest.mark.parametrize("unit", ["USD", "£", "US$", ""])
@pytest.mark.parametrize("span", ["year", "twelve months", "12 months"])
def test_annual_decrease_reconciles_matching_original_levels(unit, span):
    text = (f"Material costs decreased from {unit}15.42 million for the {span} ended 31 March 2010 "
            f"to {unit}15.41 million for the {span} ended 31 March 2011.")
    facts, _ = example(subject="Annual material costs", before="Even ",
                       mention="the annual material-costs decrease", proof=text)
    assert not check(facts)


@pytest.mark.parametrize("proof", [
    OTHER + ".", "Projected " + EVENT + ".", "If " + EVENT + ".", "The retail " + EVENT + ".",
    EVENT.replace("increased", "has not increased") + ".",
    EVENT.replace("increased", "decreased") + ".",
    EVENT.replace("1,500", "1,200"), EVENT.replace("1,500", "500"),
    EVENT.replace("1,500", "(1,500)"), EVENT.replace("1,500", "1,5"),
    EVENT.replace("1,500", "EUR1,500"), EVENT.replace("units", "cases", 1),
    EVENT.replace("2019", "2017"), EVENT.replace("2019", "2021"),
    EVENT.replace("30, 2018", "31, 2018"), EVENT.replace("June", "May", 1),
    EVENT.replace("6 months", "five months"), EVENT.replace("six", "zero"),
    EVENT.replace("six\nmonths", "year").replace("6 months", "year"),
    EVENT.replace("June 30, 2019", "2019"), EVENT + ". " + EVENT + ".",
    EVENT + ". " + OTHER.removeprefix("Adjusted ") + ".",
])
def test_no_inference_from_omitted_reversed_mismatched_or_ambiguous_evidence(proof):
    facts, _ = example(proof=proof)
    assert "direction_scope_ambiguous" in {issue.code for issue in check(facts)}


def test_an_explicit_annual_event_does_not_compete_with_an_interim_comparison():
    annual = OTHER.removeprefix("Adjusted ").replace("six\nmonths", "year").replace("6 months", "year")
    facts, _ = example(proof=annual + ". " + EVENT + ".")
    assert not check(facts)


@pytest.mark.parametrize("fields", [
    dict(subject="Annual service volume"), dict(subject="Interim adjusted service volume"),
    dict(subject="Interim service volume decrease"), dict(mention="The interim volume increase"),
    dict(mention="The annual service-volume increase"), dict(mention="The interim service-volume decrease"),
    dict(after=" of ten percent cannot establish demand."), dict(after=" in 2019 cannot establish demand."),
    dict(link="aspect"),
])
def test_proof_cannot_transfer_to_another_declaration_or_validate_a_quantity(fields):
    facts, _ = example(**fields)
    assert check(facts)


def test_never_join_two_sources_and_preserve_original_reference_coordinates():
    owner = example()[0].limitation
    a = owner.text.index("increase")
    b = a + len("increase")
    proof = Reference(42, 300, 300 + len(PROOF), PROOF, 2)
    local = replace(owner, evidence=(proof,))
    event = reported_change(local, a, b)
    assert event == Reference(42, proof.start + PROOF.index(EVENT),
                              proof.start + PROOF.index(EVENT) + len(EVENT), EVENT, 2)
    assert reported_change(local, a + 1, b) is None
    assert reported_change(replace(local, role=Role.DECISION), a, b) is None
    assert reported_change(replace(local, evidence=(replace(proof, end=50),)), a, b) is None
    cut = PROOF.index("1,500")
    split = (replace(proof, text=PROOF[:cut], end=300 + cut),
             replace(proof, text=PROOF[cut:], start=300 + cut))
    assert reported_change(replace(local, evidence=split), a, b) is None
