import pytest

from adaptive_document_agent.agent.reported_source_context import (
    QualifiedSourceCopy, qualified_source_statement, reported_source_components)
from adaptive_document_agent.models.executive_brief import BriefQuote
from adaptive_document_agent.services.claim_facts import Role, validation_view
from adaptive_document_agent.services.source_condition_facts import source_conditions


def accepted(description, quotes):
    item = QualifiedSourceCopy(scope="the reported measure", description=description,
                               quote=quotes[0], continuation_quotes=quotes[1:])
    raw = item.model_dump()
    text = qualified_source_statement(item)
    _, parts = reported_source_components("Assess retention. " + text, quotes, declared=[item])
    assert item.model_dump() == raw
    return parts == [text]


@pytest.mark.parametrize("term,subject", [
    ("two-week", "trial"), ("six-month", "licence"), ("one-year", "subscription"),
    ("ten-day", "enrolment window"), ("three-hour", "orientation"),
])
def test_qualified_source_attribute_carries_its_own_proof(term, subject):
    phrase = f"after the {term} {subject}"
    copy = f"attributes renewals to outreach {phrase} expired."
    quote = BriefQuote(page=19, text=f"Members received notices {phrase} period ended.")
    fact, = source_conditions(copy, [quote])
    assert fact.text == term
    assert fact.scope == "after the " + subject
    ref, = fact.evidence
    assert ref.quote_index == 0 and ref.page == 19
    assert quote.text[ref.start:ref.end] == ref.text == phrase + " period"
    assert len(validation_view(copy, (fact,), Role.CONDITION)) == len(copy)
    assert accepted(copy, [quote])


@pytest.mark.parametrize("changed", [
    "before the two-week trial", "after the two-week review", "after the two-month trial",
    "after the three-week trial", "after the domestic two-week trial",
    "not after the two-week trial", "after the two-week trial with 35 subscribers",
    "after the two-week trial at a rate of five percent", "after the two-week trial and one more week",
])
def test_condition_does_not_authorize_a_different_fact(changed):
    quotes = [BriefQuote(page=12, text="The offer closed after the two-week trial expired.")]
    assert not accepted(f"describes access {changed}.", quotes)


def test_no_cross_quote_join_or_lending_another_drivers_sources():
    quotes = [BriefQuote(page=1, text="The event closed after the two-week"),
              BriefQuote(page=2, text="trial ended at the venue.")]
    copy = "describes access after the two-week trial ended."
    assert not source_conditions(copy, quotes)
    assert not accepted(copy, quotes)
    owner = BriefQuote(page=3, text=copy)
    item = QualifiedSourceCopy(scope="the reported measure", description=copy, quote=quotes[0])
    assert not reported_source_components("Assess retention. " + qualified_source_statement(item), [*quotes, owner],
                                           declared=[item])[1]


@pytest.mark.parametrize("phrase", [
    "a measured duration of two years", "after the one-year increase",
    "after the two-year growth", "the project lasted one year", "after the 3% decline",
])
def test_even_literal_measured_results_need_bound_rows(phrase):
    text = "describes the results " + phrase + "."
    assert not accepted(text, [BriefQuote(page=9, text=text)])
