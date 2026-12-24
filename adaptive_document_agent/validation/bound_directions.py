"""Project declared subjects onto their own occurrences before inferring row ownership."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from adaptive_document_agent.services.claim_facts import Fact, Reference


@dataclass(frozen=True)
class Clause:
    text: str
    offset: int
    previous: str
    section: str
    section_start: int
    statement: Fact | None
    arguments: tuple[Fact, ...] = ()


def narrative_clauses(message, judgment, split):
    from adaptive_document_agent.services.claim_facts import BoundNarrative

    sections = (judgment.sections(message) if isinstance(judgment, BoundNarrative)
                else [(0, message, None)])
    for start, text, fact in sections:
        previous, cursor = "", 0
        for clause in split(text):
            pos = text.index(clause, cursor)
            yield Clause(clause, start + pos, previous, text, start, fact,
                         judgment.arguments if fact else ())
            previous, cursor = clause, pos + len(clause)


@dataclass(frozen=True)
class SourceDirection:
    """Clause-local direction with a field-local owner and physical source coordinates."""
    start: int
    end: int
    owner: Fact
    proof: Reference | None
    problem: str = ""


def _source_span(owner, start, end):
    """Verify co-occurrence in ONE local quote. A direction alone cannot establish support.

    The declaration specifies the subject and role. Match the change together with
    adjoining wording inside its mention. No joins across quotes or fields.
    """
    from adaptive_document_agent.services.claim_facts import Reference, tokens

    def words(text):
        return [t for t in tokens(text) if t.value != "\n"]

    mention = owner.mention
    a, b = min(start, mention.start), max(end, mention.end)
    external = a != mention.start or b != mention.end
    phrase = words(owner.text[a:b])
    first = next((i for i, t in enumerate(phrase) if t.start == start - a), None)
    last = next((i for i, t in enumerate(phrase) if t.end == end - a), None)
    if first is None or last is None:
        return None
    for proof in owner.evidence:
        original = words(proof.text)
        for i, token in enumerate(original):
            if token.value != phrase[first].value:
                continue
            left, right = first, first + 1
            origin = i - first
            while (left and origin + left > 0
                   and original[origin + left - 1].value == phrase[left - 1].value):
                left -= 1
            while (right < len(phrase) and origin + right < len(original)
                   and original[origin + right].value == phrase[right].value):
                right += 1
            # For a predicate outside the mention, require the entire path
            # from the named subject to the predicate in one cited span.
            if external and (left or right != len(phrase)):
                continue
            context = phrase[left:first] + phrase[last + 1:right]
            if right <= last or not any(t.value.isalpha() for t in context):
                continue
            lo, hi = original[origin + left].start, original[origin + right - 1].end
            return Reference(proof.page, proof.start + lo, proof.start + hi, proof.text[lo:hi])
    return None


def _identities(text, aliases):
    key = text.casefold()
    if key in aliases:
        return {key}
    return {name for name, labels in aliases.items() if any(key == label.casefold() for label in labels)}


def predicate_conflicts(message, judgment, aliases, occurrences):
    """A shared subject cannot take a different measured label's predicate.

    Use the original decision coordinates, even if clause splitting would
    separate the verb from the mention. Never search the caption or limitation.
    """
    from adaptive_document_agent.services.claim_facts import BoundNarrative

    if not isinstance(judgment, BoundNarrative) or not judgment.matches(message):
        return
    linked = [a for a in judgment.arguments if a.predicate or a.resource_use]
    if not linked:
        return
    owner = judgment.statements[0]
    mention = owner.mention
    declared = _identities(owner.subject, aliases)
    visible = _identities(mention.text, aliases)
    labels = list(occurrences(owner.text, aliases))
    for arg in linked:
        if declared and visible and declared.isdisjoint(visible):
            yield arg
            continue
        if arg.resource_use:
            # Other resources may share the funding action. A displayed
            # measure *inside its object* must not lose its own trend.
            use = arg.resource_use
            resource = _identities(use.subject_resource.text, aliases)
            if ((resource and visible and resource.isdisjoint(visible))
                    or any(left < use.purpose.end and use.action.start < right for left, right, _ in labels)):
                yield arg
            continue
        first, last = min(mention.start, arg.start), max(mention.end, arg.end)
        for left, right, key in labels:
            if right <= first or left >= last or mention.start <= left and right <= mention.end:
                continue
            if declared != {key}:
                yield arg
                break


def direction_owners(clause, directions, aliases, metric_spans, alias_matches):
    """Return one anchored series and any separately sourced direction occurrences.

    An exact series identity can bind a paraphrase to measured rows. An aspect
    cannot make that identification. A source-only qualification must retain
    its own proof. A row label, quantity or date still requires numeric checks.
    """
    from adaptive_document_agent.services.claim_facts import Role
    from adaptive_document_agent.services.number_words import cardinal_claim_text

    fact = clause.statement
    if fact is None:
        return None, ()
    delta = clause.offset - clause.section_start
    start, end = fact.mention.start - delta, fact.mention.end - delta
    if start >= len(clause.text) or end <= 0:
        return None, ()
    if fact.exclusion and 0 <= start < end <= len(clause.text):
        from adaptive_document_agent.services.measurement_scope import excluded_modifier
        # Check this edge before an implicit or explicit series can take
        # ownership. A second predicate or a measured object remains visible.
        obj = fact.exclusion.excluded
        if (len(directions) == 1 and obj.end <= delta + len(clause.text)
                and not any(end <= a < obj.end - delta for a, _ in metric_spans)):
            a, b, _ = directions[0]
            proof = excluded_modifier(fact, a + delta, b + delta)
            if proof:
                return None, (SourceDirection(a, b, fact, proof),)
    exact = _identities(fact.subject, aliases) if fact.mention.link != "aspect" else set()
    if (fact.role == Role.DECISION and not clause.arguments and len(directions) == 1
            and clause.text == fact.text and all(start <= a < b <= end for a, b in metric_spans)):
        # A named row may be the subject of a complete feasibility question.
        # Its terminal activity still needs its own literal purpose in evidence.
        from adaptive_document_agent.services.source_condition_facts import accompanying_activity
        visible = _identities(fact.mention.text, aliases)
        a, b, _ = directions[0]
        if len(visible) <= 1 and (not exact or visible == exact) and end < a:
            event = accompanying_activity(fact, a, b)
            if event:
                return None, (SourceDirection(a, b, fact, event),)
    if fact.subject_reference and 0 <= start < end <= len(clause.text):
        # The noun of a short reference can itself be a shared series alias.
        # Narrow only that occurrence using the verified earlier name. Do
        # not give an unrelated chart's sole series the reference by default.
        exact &= _identities(fact.subject_reference.antecedent.text, aliases)
        overlaps = {(a, b) for a, b in metric_spans if a < end and start < b}
        if overlaps:
            if len(overlaps) != 1:
                return None, ()
            a, b = next(iter(overlaps))
            if not start <= a < b <= end:
                return None, ()
            exact &= _identities(clause.text[a:b], aliases)
            start, end = a, b
        resolved = next(iter(exact)) if len(exact) == 1 else "__ambiguous_source_metric__"
        return (start, end, resolved), ()
    overlap = any(left < end and start < right for left, right in metric_spans)
    if exact and 0 <= start < end <= len(clause.text):
        # A shared short label can only narrow the declared candidates. Never
        # overwrite an independent measured label embedded in a longer phrase.
        if overlap:
            if (start, end) not in metric_spans:
                return None, ()
            visible = _identities(fact.mention.text, aliases)
            if len(visible) == 1 and visible <= exact:
                return None, ()
            exact &= visible
        metric = next(iter(exact)) if len(exact) == 1 else "__ambiguous_source_metric__"
        return (start, end, metric), ()
    if overlap or not directions:
        return None, ()
    if fact.mention.link != "aspect" and any(
            alias_matches(label, fact.subject) for labels in aliases.values() for label in labels):
        return None, ()
    source_role = (fact.role == Role.LIMITATION
                   and fact.relation in {"uncertainty", "scope_limit", "source_condition"}
                   and fact.mention.link in {"name", "aspect", "paraphrase"})
    quantified = any(c.isdigit() for c in cardinal_claim_text(clause.text))
    claims = []
    for a, b, _ in directions:
        inside = start <= a < b <= end
        if not inside:
            # Do not acquire a neighbouring predicate through an intervening
            # metric, a separate change, or the boundary of a clause.
            if not 0 <= start < end <= len(clause.text):
                continue
            lo, hi = min(a, start), max(b, end)
            if (any(lo < right and left < hi for left, right in metric_spans)
                    or any(lo <= x < y <= hi and (a, b) != (x, y) for x, y, _ in directions)):
                continue
        proof = _source_span(fact, a + delta, b + delta) if source_role else None
        if (source_role and inside and not quantified and not proof
                and 0 <= start < end <= len(clause.text)):
            from .period_change_phrase import reported_change
            proof = reported_change(fact, a + delta, b + delta)
        if not inside and not quantified and fact.role == Role.DECISION:
            from adaptive_document_agent.services.source_condition_facts import hypothetical_event
            event = hypothetical_event(fact, clause.arguments, a + delta, b + delta)
            if event:
                claims.append(SourceDirection(a, b, fact, event))
                continue
        if not inside and metric_spans and not proof:
            # This clause names a row explicitly. Its own predicate must
            # remain available to the ordinary numeric validator.
            continue
        if quantified:
            problem = "requires a bound measure for its amount or period"
        elif not source_role:
            problem = "has no declared source condition or measured subject"
        elif not proof:
            problem = "lacks a local phrase in its own cited evidence"
        else:
            problem = ""
        claims.append(SourceDirection(a, b, fact, proof, problem))
    return None, tuple(claims)
