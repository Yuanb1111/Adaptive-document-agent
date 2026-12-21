"""Resolve only source-attested references to earlier names on the same exhibit."""
from dataclasses import replace

from .claim_facts import Fact, Role, SubjectReference, WordingSpan
from .noun_forms import regular_singular
from .relation_spans import keys, occurrences, original, words


_FIELDS = {"judgment": Role.DECISION, "qualification": Role.LIMITATION}
_DETERMINERS = {"the", "this", "that", "these", "those", "such"}
_NAME_BOUNDARIES = _DETERMINERS | {
    "a", "an", "our", "its", "their", "your", "of", "for", "to", "from", "in", "on", "by", "with",
}
_BE = {"is", "are", "was", "were"}


def _same_noun(a, b):
    return a == b or regular_singular(a) == b or regular_singular(b) == a


def _names(text, name, *, question=False):
    """Only use a full noun phrase as the source of a shortened name.

    A match starting inside a longer population cannot establish identity.
    Require a local phrase boundary, never strip a preceding adjective or
    borrow the last coordinate of a joint subject.
    """
    sequence = words(text)
    positions = {word.start: i for i, word in enumerate(sequence)}
    for span in occurrences(text, name):
        i = positions[span.start]
        if not i:
            yield span
            continue
        previous = sequence[i-1].value
        if (previous in _NAME_BOUNDARIES or previous in {".", ";", "!", "?", ":", "(", "。", "；"}
                or (question and i == 1 and previous in {"can", "could", "will", "would", "do", "does",
                                                         "should", "is", "are", "did", "may"})):
            yield span


def _forms(subject, visible):
    """The reference can omit a leading qualifier, never substitute a different one."""
    name, short = keys(subject), keys(visible)
    if len(short) < 2 or short[0] not in _DETERMINERS or not name or not name[-1].isalpha():
        return None
    if not _same_noun(short[-1], name[-1]):
        return None
    full = (*name[:-1], short[-1])
    return full if len(short)-1 <= len(full) and full[-(len(short)-1):] == short[1:] else None


def opening_reference(text, subject):
    """Compatibility for a writer that copied its canonical name into the mention slot.

    Supply one candidate for proof checking. Never scan arbitrary parts of a
    sentence for a pronoun or pick one of several occurrences.
    """
    name = keys(subject)
    first = words(text)[:len(name)+1]
    if not first or first[0].value not in _DETERMINERS or any(occurrences(text, name)):
        return None
    choices = [text[first[0].start:t.end] for t in first[1:]
               if _forms(subject, text[first[0].start:t.end])]
    return choices[0] if len(choices) == 1 else None


def _prior(earlier, subject, link):
    name = keys(subject)
    for fact in earlier:
        if (fact.role not in _FIELDS.values() or not fact.mention or fact.mention.link != "name"
                or (link and fact.role != _FIELDS.get(link.antecedent))
                or keys(fact.mention.text) != name
                or fact.text[fact.mention.start:fact.mention.end] != fact.mention.text
                or keys(fact.subject)[:len(name)] != name
                or not any(hit.start == fact.mention.start and hit.end == fact.mention.end
                           for hit in _names(fact.text, name, question=fact.role == Role.DECISION))):
            continue
        # A competing population with the same head prevents ellipsis.
        if any(sum(_same_noun(t, name[-1]) for t in keys(value)) != 1
               for value in (fact.subject, fact.text)):
            continue
        for key, proof in zip(fact.passage_ids, fact.evidence, strict=True):
            if not fact.owns(key, proof) or (link and key != link.antecedent_passage):
                continue
            names = tuple(original(proof, span) for span in _names(proof.text, name))
            if names:
                yield fact, key, names


def _predicate(owner, proof, source_name, expected=None):
    """Align only the immediate assertion. Do not skip negation, dates or intervening names."""
    body = [w for w in words(owner.text) if w.start >= owner.mention.end]
    source = [w for w in words(proof.text) if w.start >= source_name.end]
    if body and source and body[0].value in _BE and source[0].value in _BE:
        body, source = body[1:], source[1:]
    n = 0
    for a, b in zip(body, source):
        if a.value != b.value or not a.value.isalpha():
            break
        n += 1
    if expected is not None:
        n = min(n, len(keys(expected)))
    if n < 2 or body[n-1].value in {"a", "an", "the", "as", "to", "in", "at", "of", "by", "not"}:
        return None

    def span(text, seq):
        a, b = seq[0].start, seq[n-1].end
        return WordingSpan(a, b, text[a:b])
    shown = span(owner.text, body)
    if expected is not None and shown.text != expected:
        return None
    return shown, original(proof, span(proof.text, source))


def named_continuation(owner, earlier):
    """An exact short mention can still point to the wrong noun.

    A named antecedent and a matching source assertion establish when a
    definite noun phrase needs the same check as a recovered reference.
    Other reference types (e.g. an aspect of a metric) keep their own roles.
    """
    mention = owner.mention
    if not mention or mention.link not in {"name", "reference"} or not earlier:
        return False
    short = keys(mention.text)
    name = keys(owner.subject)
    if not short or short == name or (short[0] in _DETERMINERS and short[1:] == name):
        return False
    if not any(
            p.mention and p.mention.link == "name" and keys(p.mention.text) == name for p in earlier):
        return False
    # A source predicate tied to the earlier name requires identity checking
    # even if BOTH the visible words and the supplied label were replaced.
    return bool(_forms(owner.subject, mention.text)) or any(
        _predicate(owner, proof, span)
        for proof in owner.evidence for span in _names(proof.text, name))


def _current(owner, form, link):
    name = keys(owner.subject)
    for key, proof in zip(owner.passage_ids, owner.evidence, strict=True):
        if not owner.owns(key, proof) or (link and key != link.passage):
            continue
        variants = list(_names(proof.text, form))
        if not variants or (link and keys(link.source_form) != form):
            continue
        if form != name and len(variants) != 1:
            continue
        for source_name in _names(proof.text, name):
            if pair := _predicate(owner, proof, source_name, link.predicate if link else None):
                original_form = source_name if form == name else variants[0]
                yield key, original(proof, source_name), original(proof, original_form), *pair


def bind_reference(owner: Fact, earlier, link=None) -> Fact:
    mention = owner.mention
    prefix = keys(owner.text[:mention.start]) if mention else ()
    # A driver completes "the source ...". Only a reporting verb and
    # complementizer may precede the reference, never a second subject.
    reported = (owner.role == Role.SOURCE and len(prefix) in {1, 2}
                and prefix[0] in {"reports", "explains", "states", "notes", "says", "discloses"}
                and prefix[1:] in {(), ("that",)})
    if (owner.role not in {Role.LIMITATION, Role.SOURCE} or not mention or mention.link != "reference"
            or len(list(occurrences(owner.text, keys(mention.text)))) != 1
            or (not link and prefix and not reported)):
        raise ValueError("A subject reference requires one visible expression in its own statement")
    form = _forms(owner.subject, mention.text)
    if not form:
        raise ValueError("Reference does not preserve the named subject")
    previous = list(_prior(earlier, owner.subject, link))
    supports = list(_current(owner, form, link))
    if len(previous) != 1 or len(supports) != 1:
        raise ValueError("Reference requires a unique local antecedent and its own source-supported predicate")
    parent, key, originals = previous[0]
    if any(p != parent and p.mention and p.mention.link == "name"
           and _same_noun(keys(p.mention.text)[-1], form[-1])
           and keys(p.mention.text) != keys(parent.mention.text) for p in earlier):
        raise ValueError("Competing antecedents for the subject reference")
    edge = SubjectReference(owner.subject, owner.role.value, owner.relation, mention,
                            parent.role.value, parent.subject, parent.mention, key, originals, *supports[0])
    return replace(owner, subject_reference=edge)


def validate_reference(owner: Fact, earlier):
    """Use the immutable relation and check its physical coordinates before projection."""
    edge = owner.subject_reference
    if not edge:
        return
    parents = [p for p in earlier if p.role.value == edge.antecedent_role
               and p.subject == edge.antecedent_subject and p.mention == edge.antecedent]
    if (len(parents) != 1 or owner.role.value != edge.role or owner.relation != edge.relation
            or owner.subject != edge.subject or owner.mention != edge.visible):
        raise ValueError("Stale subject reference owner")
    parent, = parents
    if (parent.mention.link != "name" or owner.mention.link != "reference"
            or keys(parent.mention.text) != keys(owner.subject)
            or keys(parent.subject)[:len(keys(owner.subject))] != keys(owner.subject)):
        raise ValueError("Stale antecedent identity")
    for fact, key, refs in ((parent, edge.antecedent_passage, edge.antecedent_names),
                            (owner, edge.passage, (edge.source_name, edge.source_form, edge.source_predicate))):
        if (not refs or key not in fact.passage_ids or len(fact.passage_ids) != len(fact.evidence)
                or fact.text[fact.mention.start:fact.mention.end] != fact.mention.text):
            raise ValueError("Detached subject reference")
        proof = fact.evidence[fact.passage_ids.index(key)]
        if not fact.owns(key, proof) or any(
                r.page != proof.page or not proof.start <= r.start < r.end <= proof.end
                or proof.text[r.start-proof.start:r.end-proof.start] != r.text for r in refs):
            raise ValueError("Stale subject reference evidence")
        if fact is parent:
            names = tuple(original(proof, span) for span in _names(proof.text, keys(owner.subject)))
            if names != edge.antecedent_names:
                raise ValueError("Stale antecedent coordinates")
        else:
            form = _forms(owner.subject, owner.mention.text)
            if not form or not any(original(proof, span) == edge.source_form
                                   for span in _names(proof.text, form)):
                raise ValueError("Stale subject reference form")
            if not any(original(proof, span) == edge.source_name
                       and _predicate(owner, proof, span, edge.predicate.text)
                       == (edge.predicate, edge.source_predicate)
                       for span in _names(proof.text, keys(owner.subject))):
                raise ValueError("Stale subject reference or predicate")
