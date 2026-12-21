"""Bind a named duration limit to one qualification and one original passage."""
from dataclasses import dataclass

from .claim_facts import BoundNarrative, Fact, Reference, Role, WordingSpan, tokens, validation_view
from .duration_ownership import scoped_limits, verified_scope
from .source_duration_conditions import duration_boundary


@dataclass(frozen=True)
class _Term:
    phrase: WordingSpan
    count: WordingSpan
    name: tuple[str, ...]
    boundary: tuple[str, str, str]
    prefix: tuple[str, ...]
    clause_start: int


# Require an explicit named term. A number of days spent, observed or
# forecast, or a bare "up to N days", has no such owner.
_HEADS = {"term", "terms", "window", "windows", "limit", "limits", "period", "periods"}
_LEFT = {"a", "an", "the", "our", "its", "their", "with", "under", "within", "on", "to",
         "for", "in", "and", "or", "but", "is", "are", "has", "have", "of"}
_UNSAFE = {"no", "not", "never", "without", "except", "unless", "only", "neither", "nor",
           "increase", "decrease", "change", "growth", "decline", "reporting", "measured"}


def _terms(text: str):
    words = [t for t in tokens(text) if t.value != "\n"]
    clause = 0
    for i, word in enumerate(words):
        if word.value in {".", ";", "?", "!", ","}:
            clause = i + 1
        if (word.value != "of" or i < clause + 2 or words[i-1].value not in _HEADS
                or i + 1 == len(words)):
            continue
        parsed = duration_boundary(text, words[i+1].start)
        if not parsed:
            continue
        match, boundary = parsed
        tail = text[match.end():].lstrip()
        if tail and tail[0] not in ".,;!?":
            continue  # Do not truncate a range, reporting window or further restriction.
        left = i - 1
        while left > clause and words[left-1].value not in _LEFT:
            left -= 1
        name = tuple(t.value for t in words[left:i])
        prefix = tuple(t.value for t in words[clause:left])
        if (len(name) < 2 or not all(t.isalpha() for t in name)
                or _UNSAFE.intersection(prefix + name)):
            continue
        start = words[left].start
        yield _Term(WordingSpan(start, match.end(), text[start:match.end()]),
                    WordingSpan(*match.span("number"), match["number"]), name, boundary, prefix,
                    words[clause].start)


def _same_owner(copy: _Term, source: _Term) -> bool:
    if copy.name == source.name:
        return True
    # An active verb and its recipient can qualify the same named term
    # attributively. Require both words in order, including the verb stem.
    # "offer our members ..." -> "offered member ...". No synonym search.
    if (len(source.prefix) < 2 or source.prefix[-1] not in {"our", "its", "their"}
            or len(copy.name) < 4 or len(copy.name) != len(source.name) + 1):
        return False
    verb = source.prefix[-2]
    return (verb.isalpha() and copy.name[0] == verb + ("d" if verb.endswith("e") else "ed")
            and source.name[0] in {copy.name[1], copy.name[1] + "s"}
            and copy.name[2:] == source.name[1:])


def _contains(text: str, phrase: str) -> bool:
    words = [t.value for t in tokens(text) if t.value != "\n"]
    label = [t.value for t in tokens(phrase) if t.value != "\n"]
    return bool(label) and any(words[i:i+len(label)] == label for i in range(len(words)-len(label)+1))


def _linked(owner: Fact, term: _Term, proof: Reference, original: _Term) -> bool:
    """Keep the qualification's anchor in the clause owning the limit.

    A separate sentence in the passage can identify the qualified population
    only when it explicitly repeats the same named term.
    """
    mention = owner.mention
    if not term.clause_start <= mention.start < mention.end <= term.phrase.end:
        return False
    if _contains(proof.text[original.clause_start:original.phrase.end], mention.text):
        return True
    if term.name == original.name:
        return False
    # In the recipient construction, the term name follows the recipient.
    name = " ".join(original.name[1:])
    following = proof.text[original.phrase.end:].lstrip()
    if not following.startswith("."):
        return False
    sentence = following[1:].partition(".")[0]
    return _contains(sentence, mention.text) and _contains(sentence, name)


def _candidates(owner: Fact, proof: Reference, declaration=None):
    if (owner.role != Role.LIMITATION or not owner.mention or not owner.subject
            or proof not in owner.evidence):
        return
    originals = list(_terms(proof.text))
    for term in _terms(owner.text):
        named_aspect = (owner.mention.link == "aspect"
                        and (owner.mention.start, owner.mention.end) == (term.phrase.start, term.phrase.end))
        if named_aspect or hasattr(declaration, "source_subject"):
            if declaration is not None:
                for original in originals:
                    yield from scoped_limits(owner, proof, declaration, term, original, _UNSAFE)
            continue
        for original in originals:
            if (term.boundary != original.boundary or not _same_owner(term, original)
                    or not _linked(owner, term, proof, original)):
                continue
            literal = original.phrase
            start = original.clause_start if term.name != original.name else literal.start
            ref = Reference(proof.page, proof.start + start, proof.start + literal.end, proof.text[start:literal.end])
            operator, _, unit = term.boundary
            yield Fact(Role.CONDITION, term.count.start, term.count.end, term.count.text, (ref,),
                       scope=unit, subject=owner.subject, relation=operator, mention=owner.mention,
                       predicate=term.phrase)


def qualification_limits(owner: Fact, declarations, proofs) -> tuple[Fact, ...]:
    """A declaration selects a complete occurrence. It never authorizes a bare number."""
    if not declarations and not any(c.isdecimal() for c in owner.text):
        return ()
    bound = []
    if declarations:
        for item in declarations:
            proof = proofs.get(item.passage)
            matches = [f for f in _candidates(owner, proof, item) if f.predicate.text == item.phrase]
            if len(matches) != 1 or matches[0] in bound:
                raise ValueError("A duration limit needs one named phrase and its own qualification passage")
            bound.append(matches[0])
    else:
        # Older writers only assigned passages to the whole qualification.
        # Require a unique proof which also contains its visible subject.
        matches = [f for proof in owner.evidence for f in _candidates(owner, proof)]
        if len(matches) == 1:
            bound = matches
    return tuple(sorted(bound, key=lambda f: f.start))


def _supported(owner, fact):
    if fact.duration is None:
        return any(fact in _candidates(owner, proof) for proof in owner.evidence)
    terms = list(_terms(fact.predicate.text)) if fact.predicate else []
    return len(terms) == 1 and verified_scope(owner, fact, terms[0])


def numeric_view(text: str, narrative: BoundNarrative | None, *, qualification=False) -> str:
    """Separate only proved counts, at their exact offsets, in a numeric check buffer."""
    if not isinstance(narrative, BoundNarrative) or not narrative.limits:
        return text
    decision, owner = narrative.statements
    current = text == owner.text if qualification else narrative.matches(text)
    if not current or narrative.text != decision.text + " " + owner.text:
        raise ValueError("Stale qualification text")
    previous = 0
    for fact in narrative.limits:
        if fact.start < previous or not _supported(owner, fact):
            raise ValueError("Stale qualification term evidence")
        previous = fact.end
    view = validation_view(owner.text, narrative.limits, Role.CONDITION)
    start = 0 if qualification else len(decision.text) + 1
    return text[:start] + view + text[start + len(owner.text):]
