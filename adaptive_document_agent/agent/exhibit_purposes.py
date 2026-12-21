"""Compile prospective resource uses before splitting a decision into clauses."""
from __future__ import annotations

from adaptive_document_agent.services.claim_facts import (
    Fact, Reference, ResourceUseEvidence, Role, tokens,
)
from adaptive_document_agent.services.number_words import cardinal_claim_text
from adaptive_document_agent.validation.decision_purpose import (
    _CLASSIFIER, _DIRECT, _HISTORICAL, _MODAL, _SEPARATOR,
)

from .operating_evidence import _literal, _sentences, _subref


def _words(text):
    return [t for t in tokens(text) if t.value != "\n"]


def _links(proof, resource, activity):
    """Both ends must occur unambiguously in a single cited source sentence."""
    for sentence in _sentences(proof.text):
        origin = _literal(sentence.text, resource)
        goal = _literal(sentence.text, activity)
        if origin and goal:
            ref = _subref(proof, sentence)
            yield ref, _subref(ref, origin), _subref(ref, goal)


def _prospective(owner, action, purpose):
    if not action or not purpose or not owner.mention:
        return False
    words = _words(owner.text)
    # Historical and quantified clauses must remain available to the trend
    # validator, even if the author assigned them a prospective role.
    if any(t.value in _HISTORICAL or t.value in _SEPARATOR for t in words[:-1]):
        return False
    if not owner.mention.end <= action.start < action.end <= purpose.start:
        return False
    if owner.text[action.end:purpose.start].strip():
        return False
    if owner.text[purpose.end:].strip().rstrip(".?!。？！"):
        return False
    # In a direct question the modality can precede the resource. In an
    # indirect test it belongs to the action itself.
    return (owner.text.rstrip().endswith(("?", "？"))
            or any(t.value in _MODAL for t in words if t.end <= action.end))


def bind_resource_use(owner: Fact, arg, proof: Reference) -> Fact:
    """Resolve one model-declared action, goal and original resource/activity pair."""
    name = _literal(owner.subject, arg.source_resource)
    if not name or not any(c.isalpha() for c in name.text):
        raise ValueError("The cited resource must identify the semantic subject")
    action = _literal(owner.text, arg.action)
    purpose = _literal(owner.text, arg.purpose)
    if not _prospective(owner, action, purpose):
        raise ValueError("Resource use needs a prospective action and its complete object")
    term = _literal(purpose.text, arg.term)
    if (not term or not term.text.isalpha() or term.text == purpose.text
            or any(t.value in _HISTORICAL for t in _words(arg.source_purpose))
            or any(c.isdigit() for c in cardinal_claim_text(arg.source_purpose))):
        raise ValueError("A resource use must name the same activity in both phrases")
    links = list(_links(proof, arg.source_resource, arg.source_purpose))
    if len(links) != 1:
        raise ValueError("Expected one sentence linking the cited resource and purpose")
    sentence, resource, activity = links[0]
    source_term = _literal(activity.text, term.text)
    if not source_term:
        raise ValueError("The cited purpose must identify the same activity")
    use = ResourceUseEvidence(arg.passage, name, action, purpose, sentence, resource, activity,
                              _subref(activity, source_term))
    fact = Fact(Role.OBJECTIVE, purpose.start + term.start, purpose.start + term.end, term.text,
                (proof,), scope=owner.relation, subject=owner.subject, relation=arg.role,
                mention=owner.mention, resource_use=use)
    fact.validate_resource_use(owner)
    return fact


def recover_resource_use(test, owner: Fact, proofs) -> tuple[Fact, ...]:
    """Older declarations can encode the whole use in their semantic subject.

    Require corroboration in three places: subject, complete decision object
    and an independently named plan in the same sentence as the resource.
    No inference from a question alone, metric proximity or a bare keyword.
    """
    from .exhibit_declarations import ResourceUse

    if test.role != "feasibility_test" or test.arguments or owner.mention.link != "name":
        return ()
    resource = _literal(owner.subject, owner.mention.text)
    if not resource:
        return ()
    words = _words(owner.text.rstrip().rstrip(".?!。？！"))
    if not words or words[-1].value not in _CLASSIFIER:
        return ()
    pairs = [(a, b) for a, b in zip(words, words[1:])
             if a.start >= owner.mention.end and a.value in _MODAL and b.value in _DIRECT]
    if len(pairs) != 1:
        return ()
    modal, verb = pairs[0]
    action = owner.text[modal.start:verb.end]
    purpose = owner.text[verb.end:words[-1].end].strip()
    declared = _literal(owner.subject, purpose)
    if not declared or declared.start < resource.end or declared.end != len(owner.subject):
        return ()
    # Locate a shared activity by its source role, never by a list of
    # movement words. Ambiguous links remain ordinary unbound copy.
    candidates = []
    for key in dict.fromkeys(test.passages):
        proof = proofs[key]
        for sentence in _sentences(proof.text):
            if not _literal(sentence.text, owner.mention.text):
                continue
            source = _words(sentence.text)
            for term, head in zip(source, source[1:]):
                if (head.value not in _CLASSIFIER or not term.value.isalpha()
                        or not _literal(purpose, term.value)):
                    continue
                candidates.append((key, sentence.text[term.start:head.end], term.value))
    if len(candidates) != 1:
        return ()
    (key, activity, term), = candidates
    try:
        arg = ResourceUse(role="resource_use", passage=key, source_resource=owner.mention.text,
                          source_purpose=activity, action=action, purpose=purpose, term=term)
        return (bind_resource_use(owner, arg, proofs[key]),)
    except ValueError:
        return ()
