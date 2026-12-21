"""Lift archived single-anchor disclosures into source-located cause branches.

This reader is only for declarations that predate graph authorship. An explicit
list shares its parent's link. Within a member a further attribution belongs to
that member. A countervailing list has its own parent link and edge polarity.
Ambiguous coordination remains a single verbatim reason.
"""
from adaptive_document_agent.services.claim_facts import CausalGraph, CauseBranch, Reference
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys, occurrences, words

from .change_evidence import _cut, direction_of
from .chart_operating_timing import _terms
from .exhibit_causality import _event_parts, _intermediate, _link_positions, _statements


def _inside(ref: Reference, part: Reference) -> bool:
    return ref.page == part.page and ref.start <= part.start < part.end <= ref.end


def _phrase(ref: Reference, start: int, end: int) -> Reference:
    """Trim layout whitespace without rewriting a character or losing the absolute origin."""
    raw = ref.text[start:end]
    if not raw.strip():
        raise ValueError("Empty branch in an archived attribution")
    return _cut(ref, start + len(raw) - len(raw.lstrip()), start + len(raw.rstrip()))


def _first_link(ref: Reference) -> Reference | None:
    # The legacy reader recognizes only relationships with an explicit source witness.
    positions = list(_link_positions(ref.text))
    for head in ("result", "consequence"):
        positions.extend((span.start, span.end) for span in occurrences(ref.text, ("as", "a", head, "of")))
    if positions:
        return _cut(ref, *min(positions))


def _offset(statement: Reference) -> Reference | None:
    """Find the source predicate, keeping qualifiers such as partial extent."""
    tokens = words(statement.text)
    for i, word in enumerate(tokens[:-1]):
        if word.value in {"offset", "counterbalanced"} and tokens[i+1].value == "by":
            first = i - 1 if i and tokens[i-1].value.endswith("ly") else i
            if first and tokens[first-1].value in {"not", "never"}:
                raise ValueError("Negated offset")
            return _cut(statement, tokens[first].start, tokens[i+1].end)


def _resumed_offset(sentence: Reference, direction: str) -> Reference | None:
    """Only an immediately adjacent, unambiguous resumption may attach to the prior event."""
    link = _offset(sentence)
    if not link:
        return
    prefix = keys(sentence.text[:link.start-sentence.start])
    resumed = (len(prefix) == 2 and prefix[0] in {"this", "these", "it"} or
               len(prefix) == 3 and prefix[0] in {"this", "these", "the"} and direction_of(prefix[1]) == direction)
    if resumed and prefix[-1] in {"is", "are", "was", "were"}:
        return link


def _enumerated(ref: Reference) -> tuple[Reference, ...]:
    """Use actual list markers to separate siblings. A bare semicolon proves no parentage."""
    seq = words(ref.text)
    positions = []
    for i in range(len(seq)-2):
        if seq[i].value != "(" or seq[i+2].value != ")":
            continue
        marker = seq[i+1].value
        if not (marker.isdecimal() or len(marker) == 1 and marker.isalpha() or set(marker) <= set("ivxlcdm")):
            continue
        j = i-1 if i and seq[i-1].value == "and" else i
        if i == 0 or j and seq[j-1].value in {";", "；", ","}:
            positions.append((seq[j-1].start if j else 0, seq[i+2].end))
    if len(positions) < 2 or positions[0][0] != 0:
        return ()
    ends = [start for start, _ in positions[1:]] + [len(ref.text)]
    items = tuple(_phrase(ref, start, end) for (_, start), end in zip(positions, ends, strict=True))
    if any(set(keys(p.text)) & {";", "；"} for p in items):
        raise ValueError("An unlabelled assertion interrupts the list of causes")
    return items


def _coordinated(ref: Reference, anchor: Reference) -> tuple[Reference, ...]:
    """Keep shared wording intact if an old anchor itself spans a conjunction."""
    seq = words(ref.text)
    link = _first_link(ref)
    limit = link.start - ref.start if link else len(ref.text)
    joins = [(s.start, s.end) for s in occurrences(ref.text, ("as", "well", "as")) if s.end <= limit]
    if not joins:
        # Preserve a compound measure, especially a quantified change in a named group.
        directed = any(direction_of(t.value) for t in seq[:3])
        terms = [i for i, t in enumerate(seq) if t.value == "and" and t.end < limit]
        for i in terms:
            token = seq[i]
            if any(t.start < limit and direction_of(t.value) for t in seq[i+1:i+3]):
                joins.append((token.start, token.end))
        if not joins and not link and not directed and not any(ch.isdigit() for ch in ref.text):
            # An anchor adjacent to a conjunction or a comma list singles out individual items.
            left, right = anchor.start - ref.start, anchor.end - ref.start
            for i in terms:
                token = seq[i]
                if (token.end <= left and not ref.text[token.end:left].strip()
                        or right <= token.start and not ref.text[right:token.start].strip()):
                    joins.append((token.start, token.end))
            if len(terms) == 1 and any(w.value == "," for w in seq[:terms[0]]):
                i, = terms
                joins = [(w.start, w.end) for w in seq[:i-1] if w.value == ","]
                joins.append((seq[i].start, seq[i].end))
    if not joins:
        return (ref,)
    pieces = []
    cursor = 0
    for start, stop in sorted(joins):
        first = ref.text[:start].rstrip().rstrip(",")
        pieces.append(_phrase(ref, cursor, len(first)))
        cursor = stop
    pieces.append(_phrase(ref, cursor, len(ref.text)))
    if (_inside(ref, anchor) and not any(_inside(piece, anchor) for piece in pieces)
            or not all(_terms(piece.text.casefold()) for piece in pieces)):
        return (ref,)
    return tuple(pieces)


def _measure(ref: Reference) -> Reference:
    """In 'a change of <amount> in X', retain the amount on the reason and X on the measure."""
    amount = _MONEY_QUANTITY.match(ref.text)
    if amount:
        suffix = [w for w in words(ref.text) if w.start >= amount.end()]
        if len(suffix) >= 2 and suffix[0].value == "in":
            return _cut(ref, suffix[1].start, suffix[-1].end)
    return ref


def _leaf_change(reason: Reference) -> tuple[str | None, Reference | None]:
    seq = words(reason.text)
    while seq and seq[-1].value in {".", ",", "。", "，"}:
        seq.pop()
    marks = [i for i, word in enumerate(seq) if direction_of(word.value)]
    if len(marks) != 1:
        return None, None
    i, = marks
    if i + 2 < len(seq) and seq[i+1].value in {"in", "of"}:
        measure = _measure(_cut(reason, seq[i+2].start, seq[-1].end))
    elif i == len(seq)-1 and i > 0:
        measure = _cut(reason, seq[0].start, seq[i-1].end)
    else:
        return None, None
    if _terms(measure.text.casefold()):
        return direction_of(seq[i].value), measure
    return None, None


def _branches(nodes: list[CauseBranch], parent: int, role: str, link: Reference,
              region: Reference, anchor: Reference) -> None:
    pieces = _enumerated(region)
    if pieces and _inside(region, anchor) and not any(_inside(p, anchor) for p in pieces):
        pieces = (region,)
    for item in pieces or _coordinated(region, anchor):
        if len(nodes) >= 32:
            raise ValueError("Too many branches in the archived attribution")
        if not pieces and set(keys(item.text)) & {";", "；"}:
            raise ValueError("A separate assertion has no shared causal evidence")
        child = _first_link(item)
        if child:
            # The shared parent link may be several siblings earlier. Use just this member
            # as the intermediate context, preserving the physical link on the graph.
            step = _intermediate(item, _cut(item, 0, 0), child)
            reason, direction = step.reason, step.direction
            measure = _measure(step.measure) if step.measure else None
        else:
            reason = item
            direction, measure = _leaf_change(reason)
        node = len(nodes)+1
        nodes.append(CauseBranch(node, parent, role, link, reason, direction, measure))
        if child:
            body = _phrase(item, child.end-item.start, len(item.text))
            _branches(nodes, node, "contributes", child, body, anchor)


def resolve_legacy_graph(excerpt: Reference, anchor: Reference, plan, scope: str
                         ) -> tuple[Reference, Reference, Reference, CausalGraph]:
    """Recover one dated event with all of its supported sibling and offset branches."""
    sentences = list(_statements(excerpt))
    index = next((i for i, s in enumerate(sentences) if _inside(s, anchor)), None)
    if index is None:
        raise ValueError("The reason must belong to one source statement")
    if _resumed_offset(sentences[index], plan.direction):
        if not index:
            raise ValueError("An offset cannot establish the event it qualifies")
        index -= 1
    statement = sentences[index]
    link = _first_link(statement)
    if not link or link.end > anchor.start:
        raise ValueError("Missing an attribution for the selected reason")
    if (preceding_offset := _offset(statement)) and preceding_offset.start < link.start:
        raise ValueError("A different event cannot supply this offset")
    previous = sentences[index-1] if index else None
    event, reason = _event_parts(excerpt, anchor, plan, scope, statement, previous, link)
    offset = _offset(reason)
    if not offset and index+1 < len(sentences):
        following = sentences[index+1]
        offset = _resumed_offset(following, plan.direction)
        if offset:
            reason = _cut(excerpt, reason.start-excerpt.start, following.end-excerpt.start)
    nodes = []
    primary = reason.text[:statement.end-reason.start]
    if offset and offset.start < statement.end:
        primary = reason.text[:offset.start-reason.start].rstrip().rstrip(",")
    _branches(nodes, 0, "contributes", link, _phrase(reason, 0, len(primary)), anchor)
    if offset:
        counter = _phrase(reason, offset.end-reason.start, len(reason.text))
        if set(keys(counter.text)) & {"not", "never", "neither", "without", "no"}:
            raise ValueError("Missing affirmative offset evidence")
        _branches(nodes, 0, "offsets", offset, counter, anchor)
    selected = [n.node for n in nodes if _inside(n.reason, anchor)]
    if len(selected) != 1:
        raise ValueError("The selected reason must belong to one causal branch")
    return event, link, reason, CausalGraph(tuple(nodes), selected[0])
