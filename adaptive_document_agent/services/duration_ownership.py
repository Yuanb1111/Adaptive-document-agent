"""Link a qualification's visible term to a separately named source population."""
from __future__ import annotations

from .claim_facts import DurationEvidence, Fact, Reference, Role, WordingSpan, tokens


def _words(text):
    return [w for w in tokens(text) if w.value != "\n"]


def _keys(text):
    return tuple(w.value for w in _words(text))


def _unique(text, keys):
    words = _words(text)
    values = tuple(w.value for w in words)
    hits = [i for i in range(len(words) - len(keys) + 1) if values[i:i+len(keys)] == keys]
    if not keys or len(hits) != 1:
        return None
    start, stop = words[hits[0]].start, words[hits[0] + len(keys) - 1].end
    return WordingSpan(start, stop, text[start:stop])


def _ref(proof, start, end):
    return Reference(proof.page, proof.start + start, proof.start + end, proof.text[start:end])


def _subjects(owner, declaration, statement):
    """Account for the entire semantic subject, including a separately printed topic."""
    names = _keys(owner.subject)
    declared = getattr(declaration, "source_subject", None)
    candidates = [names]
    context = owner.text[:owner.mention.start]
    for i in range(1, len(names)):
        if _unique(context, names[i:]):
            candidates.append(names[:i])
    for keys in candidates:
        if declared is not None and keys != _keys(declared):
            continue
        label = _unique(owner.subject, keys)
        source = _unique(statement, keys)
        if label and source and any(w.isalpha() for w in keys):
            yield label, source


def scoped_limits(owner, proof, declaration, term, original, unsafe):
    """Verify the term and its recipient together before following a source reference.

    Both spans belong to one specific passage of this qualification. A
    recipient cannot be stripped off a term without proof of its identity.
    """
    if (owner.mention.link != "aspect" or owner.role != Role.LIMITATION
            or owner.relation not in {"scope_limit", "source_condition", "uncertainty"}
            or (owner.mention.start, owner.mention.end) != (term.phrase.start, term.phrase.end)
            or term.phrase.text != declaration.phrase or term.boundary != original.boundary
            or not owner.owns(declaration.passage, proof)):
        return
    phrase = _unique(original.phrase.text, _keys(term.phrase.text))
    if not phrase or phrase.end != len(original.phrase.text):
        return
    first = original.phrase.start + phrase.start
    end = original.phrase.end
    prefix = proof.text[original.clause_start:first]
    recipient = getattr(declaration, "source_recipient", None)
    if recipient is None:
        # Only recover the single-recipient construction already supported
        # for attributive statements. Never drop a population qualifier.
        if (len(original.name) != len(term.name) + 1 or len(original.prefix) < 2
                or original.prefix[-1] not in {"our", "its", "their"}):
            return
        group = (original.prefix[-1], original.name[0])
    else:
        group = _keys(recipient)
    who = _unique(prefix, group)
    if (not who or len(group) < 2 or not all(w.isalpha() for w in group)
            or prefix[who.end:].strip() or not prefix[:who.start].strip()
            or (len(group) > 2 and not _unique(owner.text, group[1:]))
            or (original.prefix and original.prefix[-1] in {"our", "its", "their"}
                and group[0] != original.prefix[-1])
            or original.clause_start + who.start > original.phrase.start):
        return

    def at(span, origin):
        return _ref(proof, origin + span.start, origin + span.end)

    def linked(label, subject, repeated_name=None, repeated_recipient=None):
        link = DurationEvidence(declaration.passage, owner.relation, label,
                                at(who, original.clause_start), _ref(proof, first, end),
                                at(original.count, 0), subject, repeated_name, repeated_recipient)
        operator, _, unit = term.boundary
        return Fact(Role.CONDITION, term.count.start, term.count.end, term.count.text,
                    (proof,), scope=unit, subject=owner.subject, relation=operator,
                    mention=owner.mention, predicate=term.phrase, duration=link)

    direct = list(_subjects(owner, declaration, prefix[:who.start]))
    if direct:
        for label, subject in direct:
            yield linked(label, at(subject, original.clause_start))
        return
    # Do not search the rest of the page, merge separate passages or use
    # a number in the confirming statement as the original limit.
    tail = proof.text[end:]
    if not tail.lstrip().startswith("."):
        return
    offset = end + tail.index(".") + 1
    stop = next((w.start for w in _words(proof.text[offset:]) if w.value in ".!?;"),
                len(proof.text) - offset)
    statement = proof.text[offset:offset+stop]
    name = _unique(statement, term.name)
    repeated = _unique(statement, group)
    if (not name or not repeated or name.end > repeated.start
            or unsafe.intersection(_keys(statement))):
        return

    for label, subject in _subjects(owner, declaration, statement):
        if subject.end <= name.start:
            yield linked(label, at(subject, offset), at(name, offset), at(repeated, offset))


def verified_scope(owner: Fact, fact: Fact, term) -> bool:
    """Inspect retained coordinates only. Never choose a new owner or citation here."""
    edge, anchor = fact.duration, owner.mention
    if (not edge or not anchor or anchor.link != "aspect" or fact.mention != anchor
            or owner.role != Role.LIMITATION or fact.role != Role.CONDITION
            or edge.qualification_role != owner.relation or fact.subject != owner.subject
            or len(fact.evidence) != 1 or not owner.owns(edge.passage, fact.evidence[0])
            or term.boundary != (fact.relation, fact.text, fact.scope)
            or (anchor.start, anchor.end, anchor.text) != (fact.predicate.start, fact.predicate.end, term.phrase.text)
            or owner.text[anchor.start:anchor.end] != anchor.text
            or (fact.start, fact.end) != (anchor.start + term.count.start, anchor.start + term.count.end)):
        return False
    proof, label = fact.evidence[0], edge.subject_name

    def inside(parent, ref):
        return (ref is not None and ref.page == parent.page
                and parent.start <= ref.start < ref.end <= parent.end
                and parent.text[ref.start-parent.start:ref.end-parent.start] == ref.text)

    source, group, condition = edge.source_subject, edge.source_recipient, edge.source_condition
    if (not 0 <= label.start < label.end <= len(owner.subject)
            or owner.subject[label.start:label.end] != label.text
            or not all(inside(proof, span) for span in (source, group, condition))
            or not inside(condition, edge.source_count) or edge.source_count.text != fact.text
            or _keys(source.text) != _keys(label.text) or _keys(condition.text) != _keys(anchor.text)
            or group.end > condition.start
            or proof.text[group.end-proof.start:condition.start-proof.start].strip()):
        return False
    name, recipient = edge.repeated_name, edge.repeated_recipient
    if source.end <= group.start:
        return name is None and recipient is None
    return (inside(proof, name) and inside(proof, recipient)
            and condition.end <= source.start and source.end <= name.start and name.end <= recipient.start
            and _keys(name.text) == term.name and _keys(recipient.text) == _keys(group.text))
