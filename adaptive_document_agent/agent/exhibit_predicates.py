"""Bind each authored action to its owner without reconstructing a sentence."""
from adaptive_document_agent.services.claim_facts import Fact, Role, WordingSpan
from .exhibit_wording import original_span, splits_word


def local_term(text, fragment, term, *, linked=False):
    """Locate a unique literal context, then a whole term in that context."""
    first, stop = original_span(text, fragment)
    context = WordingSpan(first, stop, text[first:stop])
    left, right = original_span(context.text, term)
    start, end = first + left, first + right
    parts = text[start:end].split("-")
    if (not all(part.isalpha() for part in parts)
            or (not linked and text[start:end] == context.text and len(parts) == 1)
            or context.text == text.strip()
            or any(splits_word(text, pos) for pos in (start, end))
            or any(c in context.text for c in ".;!?。；！？\n")):
        raise ValueError("Expected a single whole term and its local subject")
    return context, start, end


def _legacy_group(owner, arguments):
    """Resolve older subject+term labels only as a corroborated group.

    No free search for a displaced term. The earlier literal pair must name
    this exact mention, and every omitted subject must be the same complete
    label with that anchor's passage. Declaration order is immaterial.
    """
    text, mention = owner.text, owner.mention
    old = {i: a for i, a in enumerate(arguments) if hasattr(a, "phrase")}
    detached = {i for i, a in old.items() if a.phrase.strip().casefold() not in text.casefold()}
    if not detached:
        return {}
    if original_span(text, mention.text) != (mention.start, mention.end):
        raise ValueError("Ambiguous shared subject")
    pairs = {}
    for i, a in old.items():
        label = a.phrase.strip().casefold()
        suffix = " " + a.term.strip().casefold()
        if not label.endswith(suffix) or label[:-len(suffix)].rstrip() != mention.text.casefold():
            continue
        if i in detached:
            _, start, end = local_term(text, a.term, a.term, linked=True)
        else:
            phrase, start, end = local_term(text, a.phrase, a.term)
            if phrase.start != mention.start or start < mention.end:
                continue
        pairs[i] = (WordingSpan(start, end, text[start:end]), start, end)
    roots = pairs.keys() - detached
    if not detached <= pairs.keys() or len(roots) != 1:
        raise ValueError("A shared predicate requires a unique literal subject and first predicate")
    first, = roots
    if any(arguments[i].passage != arguments[first].passage or pairs[i][1] <= pairs[first][2]
           for i in detached):
        raise ValueError("Conflicting shared predicate order or evidence")
    return pairs


def decision_arguments(test, owner, proofs):
    """The author chooses the relation. Python checks spans, field scope and citations."""
    from .exhibit_question_spans import direct_predicate
    group = _legacy_group(owner, test.arguments)
    facts = []
    for i, arg in enumerate(test.arguments):
        if arg.passage not in test.passages:
            raise ValueError("A term must cite its own field evidence")
        if arg.role == "resource_use":
            from .exhibit_purposes import bind_resource_use
            facts.append(bind_resource_use(owner, arg, proofs[arg.passage]))
            continue
        explicit = getattr(arg, "owner", None) == "judgment"
        linked = i in group or explicit or direct_predicate(owner, arg)
        if i in group:
            context, start, end = group[i]
        else:
            fragment = arg.predicate if explicit else arg.phrase
            context, start, end = local_term(owner.text, fragment, arg.term, linked=linked)
        fact = Fact(Role.OBJECTIVE, start, end, owner.text[start:end], (proofs[arg.passage],),
                    subject=owner.subject if linked else context.text, relation=arg.role,
                    mention=owner.mention if linked else None, predicate=context if linked else None)
        if linked:
            fact.validate_predicate(owner)
        facts.append(fact)
    if group:
        stop = max(end for _, _, end in group.values())
        if any(owner.mention.end <= f.start < stop and i not in group for i, f in enumerate(facts)):
            raise ValueError("A different argument interrupts a shared predicate group")
    return tuple(facts)
