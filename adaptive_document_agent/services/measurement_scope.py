"""Bind a stated limit on what a measure represents to its own measurement basis."""
from .claim_facts import ExclusionEvidence, Fact, Role, WordingSpan
from .number_words import cardinal_claim_text
from .relation_spans import keys, occurrences, paired_references, words


def _object(owner, declaration):
    """A single negative predicate governs a terminal object, never a second assertion."""
    tail = [w for w in words(owner.text) if w.start >= owner.mention.end]
    if tail and tail[-1].value in ".。":
        tail.pop()
    if len(tail) < 5 or tail[1].value != "not" or owner.text[owner.mention.end:tail[0].start].strip():
        return
    if declaration:
        p = keys(declaration.predicate)
        complement = keys(declaration.excluded)
        if len(p) < 3 or tuple(w.value for w in tail) != p + complement:
            return
        cut = len(p)
    else:
        # Older scope_limit declarations identify the measure but lack object
        # offsets. Only accept a closed, negated nominal predicate with one
        # complement. Leave any other construction to ordinary validation.
        if tail[0].value not in {"is", "are"} or tail[2].value not in {"a", "an"}:
            return
        cuts = [i+1 for i, word in enumerate(tail) if word.value == "of"]
        if len(cuts) != 1 or cuts[0] < 5:
            return
        cut, = cuts
    if (len(tail) - cut < 2 or any(not t.value.isalpha() or t.value in {"and", "or", "but"}
                                   for t in tail)
            or any(c.isdigit() for c in cardinal_claim_text(owner.text[tail[0].start:]))):
        return

    def span(first, last):
        a, b = tail[first].start, tail[last].end
        return WordingSpan(a, b, owner.text[a:b])
    predicate, excluded = span(0, cut-1), span(cut, -1)
    if declaration and (predicate.text != declaration.predicate or excluded.text != declaration.excluded):
        return
    return predicate, excluded


def _basis(owner, decision, declaration):
    """Only the supported side of an exclusion is a source assertion.

    A reference needs a local antecedent, a shared subject and the same
    quotation. A named measure may instead establish its own identity.
    """
    name_text = owner.subject
    prefix = owner.text[:owner.mention.start]
    if owner.mention.link == "reference":
        if (not decision or decision.role != Role.DECISION or not decision.mention
                or decision.mention.link != "name" or keys(decision.mention.text) != keys(decision.subject)):
            return
        name_text = decision.subject
        # A reference cannot silently introduce a different population. Any
        # extra qualifier in its declared name must appear in the basis text.
        anchors = list(occurrences(owner.subject, keys(name_text)))
        if len(anchors) != 1:
            return
        anchor, = anchors
        qualifier = keys(owner.subject[:anchor.start] + " " + owner.subject[anchor.end:])
        if any(word.isalpha() and word not in keys(prefix) for word in qualifier):
            return
    elif owner.mention.link != "name" or keys(owner.mention.text) != keys(name_text):
        return
    grammatical = {"a", "an", "the", "and", "or", "of", "in", "at", "is", "are", "to", "for",
                   "from", "by", "on", "upon", "with", "after", "before", "as", "that", "-"}
    if declaration:
        name, basis = keys(declaration.source_subject), keys(declaration.basis)
        if (not set(name) - grammatical or not set(basis) - grammatical or not any(occurrences(name_text, name))
                or not all(t.isalpha() or t == "-" for t in name + basis)):
            return
        choices = [(name, basis)]
    else:
        # Recover a unique *pair* in one sentence. A lone matching word
        # anywhere in the page or in a different field is insufficient.
        # Use whole words of the named antecedent, never fragments of
        # compounds. Restrict to a single clause that states the basis.
        names = {s for s in keys(name_text) if s.isalpha() and s not in grammatical
                 and any(occurrences(name_text, (s,)))}
        basis_words = {w for w in keys(prefix) if w.isalpha() and w not in grammatical and w not in names}
        choices = [((s,), (w,)) for s in names for w in basis_words]
    for name, basis in choices:
        visible = list(occurrences(prefix, basis))
        if len(visible) != 1 or (declaration and visible[0].text != declaration.basis):
            continue
        for key, who, support in paired_references(owner, name, basis):
            if declaration and key != declaration.passage:
                continue
            if owner.mention.link == "reference" and not decision.owns(
                    key, owner.evidence[owner.passage_ids.index(key)]):
                continue
            yield key, visible[0], who, support


def bind_exclusion(owner: Fact, decision: Fact, declaration=None):
    if owner.role != Role.LIMITATION or owner.relation != "scope_limit" or not owner.mention:
        return None
    parts = _object(owner, declaration)
    if not parts:
        return None
    options = list(_basis(owner, decision, declaration))
    if len(options) != 1:
        return None
    key, basis, subject, support = options[0]
    return ExclusionEvidence(key, owner.subject, owner.mention, basis, *parts, subject, support)


def excluded_modifier(owner, start, end):
    """Only a modifier at the head of the excluded object can belong to this edge."""
    edge = owner.exclusion
    if not edge or edge.excluded.start != start:
        return None
    if (owner.role != Role.LIMITATION or owner.relation != "scope_limit"
            or owner.subject != edge.subject or owner.mention != edge.mention
            or not 0 <= edge.basis.start < edge.basis.end <= edge.mention.start < edge.mention.end
            <= edge.predicate.start < edge.predicate.end <= start < end < edge.excluded.end <= len(owner.text)
            or any(owner.text[x.start:x.end] != x.text for x in (
                edge.basis, edge.mention, edge.predicate, edge.excluded))
            or end != start + words(edge.excluded.text)[0].end
            or keys(edge.basis.text) != keys(edge.source_basis.text)
            or (edge.passage, edge.source_subject, edge.source_basis) not in paired_references(
                owner, keys(edge.source_subject.text), keys(edge.source_basis.text))):
        raise ValueError("Stale measurement scope binding")
    return edge.source_basis
