"""Editorial placeholder checks must not alter a bound limitation or its sources."""
from copy import deepcopy
import pytest

from adaptive_document_agent.models import PresentationPlan, PresentationSlide
from adaptive_document_agent.validation.cross_slide_validator import CrossSlideValidator


def check(text, *, extra=None, repair=True):
    bullets = [text, *([extra] if extra else []), 'The source states, “Delivery times remain unknown.”']
    ids = [['amount'], *([['other']] if extra else []), []]
    slide = PresentationSlide(id="conditions", slide_type="analysis", title=text, message=text,
                              bullets=bullets, observation_ids=['amount', 'other'], bullet_observation_ids=ids)
    original = deepcopy(slide)
    plan = PresentationPlan(title="Operations", slides=[slide])
    issues = CrossSlideValidator(plan, []).validate_and_repair(auto_repair=repair)
    return slide, original, [i for i in issues if i.code.startswith("banned_placeholder")]


@pytest.mark.parametrize("text", [
    "The final position remains unknown.",
    "The final amount is still unknown, so confirm the terms.",
    "Adjustments remain unknown until the order is completed.",
    "Its range was unknown at the time.",
    "It is unknown whether the contract will be renewed.",
    "Residual obligations are currently unknown",
    "The result may be unknown to the reader.",
    "The cost was uncertain. It remained unknown for months.",
])
@pytest.mark.parametrize("repair", [True,False])
def test_natural_uncertainty_preserves_the_entire_field_and_observation_order(text,repair):
    slide, original, issues = check(text, repair=repair)
    assert not issues
    assert slide == original


@pytest.mark.parametrize("sentinel", ["unknown", "UNKNOWN", "None", "null", "NaN", "undefined"])
@pytest.mark.parametrize("repair", [True,False])
def test_literal_markers_alongside_a_proved_qualification_still_trigger_qa(sentinel,repair):
    text = "The final resolution is unknown."
    slide, original, issues = check(text, extra=sentinel, repair=repair)
    assert len(issues) == 1
    if repair:
        assert issues[0].code == "banned_placeholder_repaired"
        assert slide.bullets == original.bullets[::2]
        assert slide.bullet_observation_ids == [['amount'], []]
    else:
        assert issues[0].code == "banned_placeholder_found" and slide == original


@pytest.mark.parametrize("sentinel", ["Owner: unknown", "Issuer unknown", "Risk=UNKNOWN",
                                     "unknown value", "May be unknown value", "NaN"])
def test_value_labels_are_distinct_from_a_statement_in_the_same_field(sentinel):
    text = "Timing remains unknown. " + sentinel
    slide, _, issues = check(text)
    assert len(issues) == 3
    assert all(wording.startswith("Timing remains unknown.") for wording in
               (slide.title,slide.message,slide.bullets[0]))
    assert slide.message.casefold().count("unknown") == 1
