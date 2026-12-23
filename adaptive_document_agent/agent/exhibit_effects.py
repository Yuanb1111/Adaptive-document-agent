"""Evidence for a change contributing to or offsetting a different outcome."""
from typing import Literal

from pydantic import Field

from adaptive_document_agent.services.claim_facts import Reference
from adaptive_document_agent.services.component_membership import membership_names
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.relation_spans import keys, occurrences, original

from .chart_operating_timing import _CAUSE
from .exhibit_causality import _statements
from .exhibit_continuation import COUNTERWEIGHTS, _adjacent
from .exhibit_declarations import WiderEffect


class EffectLink(StrictStructuredOutput):
    """The author chooses the relationship and quotes its literal connecting words."""
    kind: Literal["contributes_to", "partly_offsets"]
    passage: str = Field(min_length=1)
    source_link: str = Field(min_length=1, max_length=240, description=(
        "Copy just the connecting words attributing the wider change to the component. "
        "Stop before the list marker, amount or component name."
    ))


class SourcedEffect(EffectLink, WiderEffect):
    """The ordered plan additionally records the local component position."""


class MemberLink(StrictStructuredOutput):
    """A part belongs to a whole. Neither name includes a change or a quantity."""
    kind: Literal["component_of"]
    passage: str = Field(min_length=1)
    component_passage: str = Field(min_length=1)
    source_component: str = Field(min_length=1, max_length=200)
    source_whole: str = Field(min_length=1, max_length=200)
    source_link: str = Field(min_length=1, max_length=120)


def _check_role(kind: str, link: str) -> None:
    terms = set(keys(link))
    offset = terms & COUNTERWEIGHTS
    if (not any(t.isalpha() for t in terms)
            or terms <= {"and", "or", "of", "to", "in", "with", "by", "the", "a", "an"}
            or offset and kind != "partly_offsets"
            or kind != "contributes_to" and not offset and _CAUSE.search(link.casefold())):
        raise ValueError("The link conflicts with the declared wider relationship")


def verify_effect_link(driver, proofs: tuple[Reference, ...], component: str, movement) -> None:
    """Bind one literal relationship. Only a verified parent window can supply a prior subject."""
    relation = driver.relation
    if relation.passage not in driver.passages:
        raise ValueError("An effect must cite its own connecting passage")
    proof = proofs[driver.passages.index(relation.passage)]
    part, whole = keys(component), keys(driver.subject)
    if relation.kind == "component_of":
        part, whole = keys(relation.source_component), keys(relation.source_whole)
        if (part, whole) not in membership_names(component, driver.subject):
            raise ValueError("Membership requires the two named subjects")

    _check_role(relation.kind, relation.source_link)
    if movement and (context := movement.offset_context) and relation.kind == "partly_offsets":
        if (context.subject != driver.subject or context.comparison.page != proof.page
                or not proof.start <= context.comparison.start < context.offset.end <= proof.end
                or " ".join(context.link.text.split()) != " ".join(relation.source_link.split())
                or [original(proof, span) for span in occurrences(
                    proof.text, keys(relation.source_link))] != [context.link]):
            raise ValueError("The offset belongs to a different comparison or passage")
        return
    negative = {"not", "never", "without", "neither", "no", "excluding", "except"}
    matches = 0
    for statement in _statements(proof):
        for span in occurrences(statement.text, keys(relation.source_link)):
            link = original(statement, span)
            before, after = statement.text[:span.start], statement.text[span.end:]
            if (" ".join(span.text.split()) != " ".join(relation.source_link.split())
                    or negative.intersection((*keys(before)[-2:], *keys(span.text), *keys(after)[:2]))):
                continue
            if any(any(occurrences(before, a)) and any(occurrences(after, b))
                   for a, b in ((part, whole), (whole, part))):
                matches += 1
            elif movement and movement.window and relation.kind != "component_of":
                # A dated parent may introduce a list in the very next sentence.
                window, event = movement.window, movement.causal.event
                if (window.page == proof.page == event.page
                        and proof.start <= window.start < window.end <= statement.start
                        and _adjacent(proof, window, statement) and not before.strip()
                        and any(occurrences(window.text, whole))
                        and link.end <= event.start < event.end <= statement.end
                        and any(occurrences(event.text, part))
                        and (_CAUSE.search(link.text.casefold()) or COUNTERWEIGHTS.intersection(keys(link.text)))):
                    matches += 1
    if matches != 1:
        raise ValueError("Expected one local source link between the component and the wider subject")
