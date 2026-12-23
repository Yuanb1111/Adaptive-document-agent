"""A part/whole relation can own a determiner, never a measured count."""
from .claim_facts import Fact, MembershipEvidence, Reference, Role, WordingSpan
from .number_words import cardinal_claim_text
from .relation_spans import keys, occurrences, paired_references, words


_CONTAINS = {"includes", "include", "including", "comprises", "comprise", "contains", "contain", "encompasses"}
_EXCLUDES = {"not", "without", "excluding", "except", "excludes", "never", "neither"}


def check_membership_order(between, *, whole_first):
    """An explicit containment predicate cannot reverse the source roles in a scope limit."""
    terms = set(keys(between))
    if terms & _CONTAINS and (not whole_first or terms & _EXCLUDES):
        raise ValueError("Contradictory table membership")
    if whole_first and terms & {"excludes", "excluding", "except", "without"}:
        raise ValueError("Contradictory table membership")


def membership_names(component: str, whole: str):
    """Keep every distinguishing word. A shared measure can follow both category names."""
    a, b = keys(component), keys(whole)
    if not a or not b or a == b:
        return
    yield a, b
    shared = 0
    while shared < min(len(a), len(b)) and a[-1-shared] == b[-1-shared]:
        shared += 1
    if shared and shared < min(len(a), len(b)):
        yield a[:-shared], b[:-shared]


def _predications(whole, member, parent):
    """Locate the literal membership slot of the *named* component.

    The model has already named both owners and selected component_of.
    Do not generalize this to a count of members, units, shares or events.
    """
    text = whole.text
    seq = words(text)
    for part in occurrences(text, member):
        if part.start < whole.mention.end and whole.mention.start < part.end:
            continue
        tail = [w for w in seq if w.start >= part.end]
        if len(tail) < 5:
            continue
        verb, article, head, link = tail[:4]
        if (verb.value not in {"as", "is", "was"} or not article.value.isalpha()
                or cardinal_claim_text(article.value) != "1"
                or head.value not in {"component", "part", "member", "element", "constituent"}
                or link.value != "of"):
            continue
        # The complement either names the declared whole or points back
        # to that very name in this sentence, after it named the component.
        end = next((w.start for w in tail[4:] if not w.value.isalpha() and w.value != "-"), len(text))
        target = keys(text[link.end:end])
        if target[:1] == ("the",):
            target = target[1:]
        if target not in (parent, keys(whole.subject)):
            if (len(target) < 2 or target[0] not in {"broader", "wider", "overall"}
                    or whole.mention.end >= part.start):
                continue
            antecedent = text[whole.mention.end:part.start]
            if (any(t in ".;!?。；！？" for t in antecedent)
                    or len(list(occurrences(antecedent, member))) != 1):
                continue
        yield (part, WordingSpan(article.start, article.end, text[article.start:article.end]),
               WordingSpan(verb.start, end, text[verb.start:end]))


def _link(proof, whole, part, declaration):
    """Require a literal relationship between the names, not just two neighbours."""
    first, last = sorted((whole, part), key=lambda ref: ref.start)
    between = proof.text[first.end-proof.start:last.start-proof.start]
    values = keys(between)
    if _EXCLUDES & set(values):
        return None
    if declaration:
        spans = list(occurrences(between, keys(declaration.source_link)))
    elif first == whole:
        # Old component_of records have no source_link. Only reconstruct
        # literal containment, never an arbitrary association or comparison.
        spans = [w for w in words(between) if w.value in _CONTAINS]
    else:
        return None
    if len(spans) != 1:
        return None
    link, = spans
    text = between[link.start:link.end]
    if declaration and (text != declaration.source_link or not text.strip()
                        or set(keys(text)) <= {"a", "an", "the", "and", "or", "with", "versus", "vs"}
                        or not text[0].isalpha() or not text[-1].isalpha()):
        return None
    return Reference(proof.page, first.end + link.start, first.end + link.end, text)


def membership(whole: Fact, part: Fact, declaration=None):
    """Find one complete path through both cited drivers, never a page-wide word match."""
    if (whole.role != Role.SOURCE or part.role != Role.SOURCE or whole.relation != "component_of"
            or not whole.component_driver or part.component_driver is not None
            or not part.scope or part.scope != whole.scope
            or not all(f.mention and f.mention.link == "name" and f.evidence
                       and f.text[f.mention.start:f.mention.end] == f.mention.text
                       and keys(f.mention.text) == keys(f.subject) for f in (part, whole))):
        return None
    found = []
    for member, parent in membership_names(part.subject, whole.subject):
        if declaration and (keys(declaration.source_component) != member
                            or keys(declaration.source_whole) != parent):
            continue
        positions = list(_predications(whole, member, parent))
        if not positions:
            continue
        # When the names omit a common measure it must occur in the
        # selected proofs of both drivers, never just a neighbouring quote.
        suffix = keys(part.subject)[len(member):]
        proofs = [(key, ref) for key, ref in zip(part.passage_ids, part.evidence, strict=True)
                  if (not declaration or key == declaration.component_passage)
                  and (not suffix or any(occurrences(ref.text, suffix)))
                  and part.owns(key, ref) and any(occurrences(ref.text, member))]
        if len(proofs) != 1:
            continue
        part_key, part_proof = proofs[0]
        for key, source_whole, source_part in paired_references(whole, parent, member):
            if declaration and key != declaration.passage:
                continue
            proof = whole.evidence[whole.passage_ids.index(key)]
            if suffix and not any(occurrences(proof.text, suffix)):
                continue
            link = _link(proof, source_whole, source_part, declaration)
            if not link:
                continue
            for spans in positions:
                if declaration and spans[-1].text != declaration.predicate:
                    continue
                found.append(MembershipEvidence(key, part_key, part.subject, part.mention,
                                                whole.subject, whole.mention, part_proof,
                                                source_part, source_whole, link, *spans))
    return found[0] if len(found) == 1 else None


def membership_conditions(items, index, raw, *, accepted):
    """Revalidate the exact same driver pair after selection, reload or a copy edit."""
    from .source_quotes import normalize_quote

    def unchanged(item, fact):
        return (item.description == fact.text and item.scope == fact.scope
                and all(any(q.page == ref.page and normalize_quote(ref.text) in normalize_quote(q.text)
                            for q in item.proof_quotes) for ref in fact.evidence))

    item = items[index]
    whole = getattr(item, "_source_fact", None)
    if not whole or not whole.membership or not whole.component_driver:
        return ()
    edge = whole.membership
    prior = whole.component_driver - 1
    if not 0 <= prior < index or prior not in accepted:
        return ()
    part = getattr(items[prior], "_source_fact", None)
    if (not part or part.role != Role.SOURCE or whole.role != Role.SOURCE
            or raw != whole.text or not unchanged(item, whole) or not unchanged(items[prior], part)
            or whole.subject != edge.whole_subject or whole.mention != edge.whole_mention
            or whole.relation != "component_of" or part.scope != whole.scope
            or part.subject != edge.component_subject or part.mention != edge.component_mention
            or not part.owns(edge.component_passage, edge.component_proof)
            or edge.passage not in whole.passage_ids):
        return ()
    proof = whole.evidence[whole.passage_ids.index(edge.passage)]
    first, last = sorted((edge.source_whole, edge.source_component), key=lambda ref: ref.start)
    if (not whole.owns(edge.passage, proof)
            or not (proof.start <= first.start < first.end <= edge.source_link.start
                    < edge.source_link.end <= last.start < last.end <= proof.end)
            or any(ref.page != proof.page or proof.text[ref.start-proof.start:ref.end-proof.start] != ref.text
                   for ref in (edge.source_whole, edge.source_link, edge.source_component))
            or any(raw[span.start:span.end] != span.text for span in
                   (edge.component, edge.determiner, edge.predicate))):
        return ()
    slot = edge.determiner
    if (not edge.component.end <= edge.predicate.start < slot.start < slot.end < edge.predicate.end
            or not slot.text.isalpha() or cardinal_claim_text(slot.text) != "1"):
        return ()
    return (Fact(Role.CONDITION, slot.start, slot.end, slot.text,
                 (edge.source_component, edge.source_whole, edge.component_proof),
                 scope=whole.scope, subject=part.subject, relation=whole.relation,
                 component_driver=whole.component_driver, predicate=edge.predicate),)
