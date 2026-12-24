"""Question bindings require literal corroboration in the authored field and its own proof."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import DeclaredExhibit, bind_statements


def example(body, mention, subject, arguments, proof):
    source = ExhibitPassages([dict(page=6, text=proof), dict(page=7, text="Only participating sites were surveyed.")])
    judgment = dict(passages=["p6.1"], subject=subject, role="feasibility_test",
                    wording=dict(body=body, mention=mention, link="name"), arguments=arguments)
    limit = dict(passages=["p7.1"], subject="Participating sites", role="scope_limit",
                 wording=dict(body="The survey covers participating sites only.",
                              mention="participating sites", link="name"), modifiers=[])
    return dict(judgment=judgment, qualification=limit, drivers=[]), source


def argument(phrase, term, role="hypothetical_input"):
    return dict(passage="p6.1", phrase=phrase, term=term, role=role)


def bind(data, source):
    return bind_statements(DeclaredExhibit.model_validate(data), source)


def compound():
    return example("Could library-activity expansion support attendance?", "library activities",
                   "Staffing and library-activity capacity", [argument("library-activity expansion", "expansion")],
                   "The library activities include training and mentoring.")


def test_attributive_name_preserves_raw_plural_literal_hyphen_and_positions():
    data, source = compound()
    saved = deepcopy(data)
    owner, _, narrative = bind(data, source)
    assert owner.text[owner.mention.start:owner.mention.end] == owner.mention.text == "library-activity"
    assert narrative.arguments[0].text == "expansion"
    assert data == saved and data["judgment"]["wording"]["mention"] == "library activities"


@pytest.mark.parametrize("change", ["unrelated", "wrong proof", "other field", "no heading",
                                    "repeated", "alternate", "partial", "deleted argument", "wrong link"])
def test_no_approximate_or_detached_name_recovery(change):
    data, source = compound()
    j = data["judgment"]
    if change == "unrelated":
        j["wording"]["mention"] = "athletic activities"
    if change == "wrong proof":
        source = ExhibitPassages([dict(page=6, text="The athletic activities include training."),
                                   dict(page=7, text="Only participating sites were surveyed.")])
    if change == "other field":
        j["arguments"][0]["passage"] = "p7.1"
    if change == "no heading":
        j["subject"] = "Library capacity"
    if change == "repeated":
        j["wording"]["body"] = "Could library-activity expansion affect library-activity demand?"
    if change == "alternate":
        j["wording"]["body"] = "Could library-activity expansion affect library activity?"
    if change == "partial":
        j["wording"]["body"] = "Could interlibrary-activity expansion help?"
    if change == "deleted argument":
        j["arguments"] = []
    if change == "wrong link":
        j["wording"]["link"] = "reference"
    with pytest.raises(ValueError):
        bind(data, source)


def predicate():
    return example("Can visitor numbers recover as hours expand?", "visitor numbers", "Site attendance",
                   [argument("recover", "recover", "intended_outcome"), argument("hours expand", "expand")],
                   "Visitor numbers are reported along with opening hours.")


def test_adjacent_predicate_keeps_its_owner_and_independent_phrase_keeps_local_subject():
    data, source = predicate()
    owner, _, narrative = bind(data, source)
    first, second = narrative.arguments
    assert first.mention == owner.mention and first.subject == "Site attendance"
    assert first.predicate.text == first.text == "recover"
    assert second.mention is None and second.subject == "hours expand"
    first.validate_predicate(owner)


@pytest.mark.parametrize("body", [
    "Did visitor numbers recover as hours expand?",
    "Can visitor numbers and fees recover as hours expand?",
    "Can visitor numbers recover or recover as hours expand?",
    "Can visitor numbers recoveries as hours expand?",
    "Can visitor numbers, recover as hours expand?",
    "Can visitor numbers recover staffing costs as hours expand?",
    "Can visitor numbers recover as hours expand.",
    "Can demand for visitor numbers recover as hours expand?",
])
def test_no_standalone_term_when_subject_or_predicate_is_uncertain(body):
    data, source = predicate()
    data["judgment"]["wording"]["body"] = body
    with pytest.raises(ValueError):
        bind(data, source)


PAIR = ("Club attendance fell in the four months ended April 30, 2027 "
        "compared with the four months ended April 30, 2026.")


def duration():
    return example("Can club attendance hold up without another four-month decline?",
                   "club attendance", "Risk of a four-month attendance decline",
                   [argument("another four-month decline", "decline")], PAIR)


def test_full_period_qualifier_kept_in_hypothetical_input_only():
    data, source = duration()
    decision, _, narrative = bind(data, source)
    assert decision.text == data["judgment"]["wording"]["body"]
    term, = narrative.arguments
    assert term.subject == "another four-month decline"
    assert term.evidence[0].text == PAIR
    assert "four-month" in narrative.direction_view(narrative.text)


@pytest.mark.parametrize("variant", ["quantity", "forecast", "digits", "year", "extra", "duration",
                                     "target", "unmatched", "wrong date", "no subject", "invalid date",
                                     "wrong topic", "wrong citation", "repeated date", "one date"])
def test_durations_cannot_authorize_measurements_dates_targets_or_foreign_evidence(variant):
    data, source = duration()
    j = data["judgment"]
    a = j["arguments"][0]
    if variant in {"quantity", "forecast", "digits", "year", "extra", "duration"}:
        replacement = dict(quantity="four-percent", forecast="next four-month", digits="4-month",
                           year="four-month 2027", extra="four-month ten percent", duration="four-year")[variant]
        j["wording"]["body"] = j["wording"]["body"].replace("four-month", replacement)
        a["phrase"] = a["phrase"].replace("four-month", replacement)
    if variant == "target":
        a["role"] = "intended_outcome"
    if variant == "unmatched":
        j["subject"] = "Attendance risk"
    if variant == "wrong citation":
        a["passage"] = "p7.1"
    if variant in {"wrong date", "no subject", "invalid date", "wrong topic", "repeated date", "one date"}:
        before, after = {"wrong date": ("April 30, 2027", "May 31, 2027"),
                         "no subject": ("Club attendance", "Operating costs"),
                         "invalid date": ("April 30, 2027", "April 31, 2027"),
                         "wrong topic": ("four months", "six months"),
                         "repeated date": ("2027", "2026"),
                         "one date": ("April 30, 2026", "last year")}[variant]
        source = ExhibitPassages([dict(page=6,text=PAIR.replace(before, after)),
                                  dict(page=7,text="Only participating sites were surveyed.")])
    with pytest.raises(ValueError):
        bind(data, source)
