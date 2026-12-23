"""Prove a single dated attribution interrupted inside a cited reason."""
from dataclasses import replace
import re

from adaptive_document_agent.services.claim_facts import ContinuedReference, Reference
from adaptive_document_agent.services.relation_spans import keys

from .exhibit_causality import resolve_cause
from .exhibit_periods import bind_single_period
from .exhibit_single import verify_single_disclosure


_FOLIO = re.compile(r"(?P<mark>[-–—]?)\s*(?P<number>[0-9]{1,6})\s*(?P=mark)")


def _page(ref, pages):
    texts = [p.text for p in pages if p.page_number == ref.page]
    if (len(texts) != 1 or not 0 <= ref.start < ref.end <= len(texts[0])
            or texts[0][ref.start:ref.end] != ref.text):
        raise ValueError("Missing, ambiguous or stale page of a continued attribution")
    return texts[0]


def _check_margins(pair, pages):
    """Only whitespace, matching running titles and consecutive folios may intervene."""
    first, second = pair.first, pair.second
    left, right = _page(first, pages), _page(second, pages)
    tail, head = left[first.end:], right[:second.start]
    if tail.strip():
        folio = _FOLIO.fullmatch(tail.strip())
        following = _FOLIO.fullmatch(right.rstrip().rsplit("\n", 1)[-1].strip())
        if (not folio or not following or folio["mark"] != following["mark"]
                or int(folio["number"]) + 1 != int(following["number"])
                or tail.count("\n") < 2 or "\n" in tail.strip()
                or not re.search(r"\n[ \t\r]*\n[ \t]*[^\n]+$", right.rstrip())):
            raise ValueError("Unverified material after the first cited body fragment")
    if head.strip():
        title = head.strip()
        if (not title.isupper() or "\n" in title or len(title) > 120 or any(c.isdigit() for c in title)
                or left.splitlines()[0].strip() != title or left[:first.start].count("\n") < 2
                or head[head.index(title)+len(title):].count("\n") < 2):
            raise ValueError("Cite the first body fragment after the repeated running title")
    prefix = left[:first.start]
    if (not first.text[-1].isalpha() or not second.text[0].islower()
            or prefix.rstrip() and not prefix.rstrip().endswith((".", "!", "?", "。"))
            and prefix[len(prefix.rstrip()):].count("\n") < 2):
        raise ValueError("Expected a complete opening and an interrupted prose sentence")


def _physical_roles(pair, causal, passages):
    """Discard matching coordinates. Every stored role must point into its own page."""
    def project(ref):
        return pair.portion(ref.start, ref.end)

    def local(ref):
        result = project(ref)
        if not isinstance(result, Reference):
            raise ValueError("A movement, attribution link or signed measure must be on one page")
        return result

    branches = tuple(replace(b, link=local(b.link), reason=project(b.reason),
                             measure=local(b.measure) if b.measure else None) for b in causal.graph.branches)
    if not any(isinstance(b.reason, ContinuedReference) for b in branches):
        raise ValueError("A cited reason must witness both sides of the page break")
    steps = tuple(replace(s, link=local(s.link), reason=project(s.reason),
                          measure=local(s.measure) if s.measure else None) for s in causal.steps)
    return replace(causal, excerpt=project(causal.excerpt), event=local(causal.event), link=local(causal.link),
                   marker=local(causal.marker), subject=local(causal.subject), anchor=project(causal.anchor),
                   reason=project(causal.reason), graph=replace(causal.graph, branches=branches),
                   steps=steps, passages=passages)


def continued_disclosure(owner, plan, coordinates, observations, pages):
    """The event and date stay on page one. Only a direct explanation may continue."""
    if (len(owner.evidence) != 2 or owner.passage_ids[0] != plan.passage or plan.window is not None
            or owner.evidence[0].page + 1 != owner.evidence[1].page
            or keys(owner.subject) != keys(plan.display_subject)):
        raise ValueError("Cite two consecutive body passages in order, starting with the dated event")
    pair = ContinuedReference(*owner.evidence)
    _check_margins(pair, pages)
    # Use the existing single-statement graph solver on just the two verified fragments.
    # Its transient text positions are projected back before returning any evidence.
    text = pair.text
    proof = Reference(0, 0, len(text), text)
    causal = resolve_cause(proof, plan, owner.subject, owner.scope, allow_alias=False)
    if (causal.link.end > len(pair.first.text) or causal.excerpt.end <= len(pair.first.text) + 1
            or causal.excerpt.text.split() != plan.evidence.split()
            or not causal.excerpt.text.endswith((".", "。"))
            or re.search(r"\n\s*\n", causal.excerpt.text)):
        raise ValueError("Cite the uninterrupted statement through the end of its explanation")
    period = bind_single_period(owner, plan, causal, coordinates, observations, pages)
    verify_single_disclosure(causal, proof, plan, period, observations, pages)
    physical = _physical_roles(pair, causal, owner.passage_ids)
    date = period.endpoint.source_period
    endpoint = replace(period.endpoint, source_name=physical.subject,
                       source_period=pair.portion(date.start, date.end))
    return physical, replace(period, endpoint=endpoint)
