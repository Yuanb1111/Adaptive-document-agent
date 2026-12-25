"""Ground authored edges in one dated disclosure. No connector grammar chooses the graph."""
from adaptive_document_agent.services.claim_facts import CausalGraph, CauseBranch
from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words

from .change_evidence import _cut
from .exhibit_causality import _direction_kind, _resumes, _statements, locate
from .exhibit_continuation import COUNTERWEIGHTS, continued_marker


_NEGATION = frozenset({"not", "never", "neither", "without", "no"})


def _inside(outer, inner):
    return outer.page == inner.page and outer.start <= inner.start < inner.end <= outer.end


def _overlap(left, right):
    return left.start < right.end and right.start < left.end


def _link(text, parent, reason, statements):
    """A citation is a locator, not a regular expression or a slice supplied by an author."""
    statement = next((s for s in statements if _inside(s, reason)), None)
    if statement is None or not any(c.isalpha() for c in text):
        raise ValueError("Each cause and link must share a source statement")
    candidates = [original(statement, span) for span in occurrences(statement.text, keys(text))]
    disjoint = [link for link in candidates if not _overlap(link, reason) and not _overlap(link, parent)]
    if len(disjoint) > 1:
        # Two different edges can use identical words. Only the interval
        # bounded by this pair of endpoints can disambiguate the citation.
        left, right = sorted((parent, reason), key=lambda r: r.start)
        disjoint = [link for link in disjoint if left.end <= link.start and link.end <= right.start]
    if len(disjoint) != 1:
        raise ValueError("Missing or ambiguous causal link in this statement")
    return disjoint[0]


def _declared_branch(item, reasons, statements):
    if item.parent not in reasons:
        raise ValueError("Unknown parent in the declared graph")
    reason = reasons[item.node]
    link = _link(item.link, reasons[item.parent], reason, statements)
    if (item.direction is None) != (item.measure is None):
        raise ValueError("A signed branch requires both direction and measure")
    measure = locate(reason, item.measure) if item.measure is not None else None
    if measure:
        outside = [t for t in words(reason.text)
                   if reason.start+t.end <= measure.start or reason.start+t.start >= measure.end]
        directions = {d for t in outside if (d := _direction_kind(t.value))}
        if (directions and directions != {item.direction} or not any(c.isalpha() for c in measure.text)
                or not any(t.value.isalpha() and t.value not in {"a", "an", "the", "of", "in"} for t in outside)):
            raise ValueError("Branch sign or measure contradicts the source")
    return CauseBranch(item.node, item.parent, item.role, link, reason, item.direction, measure)


def _edge_context(graph, event, statements, plan, proof):
    """Check provenance, local attachment and conflicts with an explicit source polarity."""
    owners = {}
    continuations = set()
    by_id = {branch.node: branch for branch in graph.branches}
    if _NEGATION.intersection(keys(event.text)):
        raise ValueError("Negated root movement")
    for branch in graph.branches:
        link, reason = branch.link, branch.reason
        if (_overlap(event, reason) or _overlap(event, link)
                or any(_overlap(link, x.reason) for x in graph.branches)):
            raise ValueError("A reason cannot supply its own link or the root movement")
        if any(_overlap(link, cited) and (branch.parent, branch.role) != owner for cited, owner in owners.items()):
            raise ValueError("A shared source link cannot change parent or role")
        owners[link] = (branch.parent, branch.role)
        parent = by_id[branch.parent].reason if branch.parent else event
        statement = next(s for s in statements if _inside(s, link))
        context = statement.text[:link.start-statement.start]
        if branch.parent and not _inside(statement, parent):
            raise ValueError("A nested branch cannot borrow another statement's subject")
        if branch.parent and parent.end <= link.start:
            between = [b for b in graph.branches if parent.end <= b.reason.start and b.reason.end <= link.start]
            if any(not any(ancestor.node == branch.parent for ancestor in graph.path(b.node)) for b in between):
                raise ValueError("A nested reason crosses an independent branch")
        if not branch.parent and not _overlap(statement, event):
            prior = [s for s in statements if event.end <= s.start < statement.start]
            if statement.start < event.end or any(not any(_inside(s, b.link) for b in graph.branches) for s in prior):
                raise ValueError("An independent statement cannot supply this root's cause")
            prefix = keys(context)
            pronoun = (len(prefix) == 2 and prefix[0] in {"this", "these", "it"}
                       and prefix[1] in {"is", "are", "was", "were"})
            if not prefix or (pronoun and prior and branch.role == "offsets"):
                # A separately quoted offset predicate can follow a directed
                # explanation. Validate both complete openings and all branches.
                continuations.add(link)
            elif not pronoun:
                _resumes(context, plan.source_subject, plan.direction, named=False)
                if (len(prefix) >= 3 and prefix[0] in {"this", "these", "the", "those"}
                        and _direction_kind(prefix[1]) and prefix[-1] in {"was", "were", "is", "are"}):
                    continuations.add(link)
        # Never interpret a date, a negated predicate or a stated offset as affirmative support.
        prefix = keys(context)
        terms = set(keys(link.text))
        # A bare origin or comparison marker cannot justify wording it as
        # "due to". Keep such modifiers in their owning literal reason.
        if keys(link.text) == ("from",):
            raise ValueError("Keep 'from' and its qualifier in the full reason. "
                             "A separate cause requires the complete attribution words.")
        if _NEGATION.intersection((*prefix[-2:], *terms, *keys(reason.text))):
            raise ValueError("Negated attribution in the declared graph")
        if terms & COUNTERWEIGHTS and branch.role != "offsets":
            raise ValueError("An explicit offset was attributed as a contributor")
        if branch.role == "offsets" and keys(link.text) in {("due", "to"), ("because", "of"), ("because",)}:
            raise ValueError("The declared offset needs its own countervailing evidence")
        if not any(t.isalpha() for t in terms - {"and", "or", "with", "then", "after", "before",
                                                  "during", "concurrent", "alongside", "in", "to", "by", "as"}):
            raise ValueError("Co-occurrence alone is not an attribution")
    # Scan only this event's statements and explicit continuations. Another
    # dated event in the same passage owns its own supporting and contrary facts.
    for statement in statements:
        if not (_overlap(statement, event) or any(_inside(statement, link) for link in owners)
                or keys(statement.text)[:1] in {("this",), ("these",), ("it",)}):
            continue
        for token in words(statement.text):
            if token.value in COUNTERWEIGHTS and not any(
                    role == "offsets" and link.start <= statement.start+token.start < link.end
                    for link, (_, role) in owners.items()):
                raise ValueError("An explicit counterweight is missing from the graph")
    if continuations:
        return continued_marker(proof, event, continuations, graph, plan)


def _solution(excerpt, statements, plan, reasons, proof):
    declaration = plan.graph
    event = reasons[0]
    anchor = locate(reasons[declaration.selected], plan.anchor)
    branches = tuple(_declared_branch(item, reasons, statements) for item in declaration.branches)
    graph = CausalGraph(branches, declaration.selected, "declared")
    validate_graph(graph, excerpt, anchor)
    marker = _edge_context(graph, event, statements, plan, proof)
    roots = [b for b in branches if not b.parent and b.role == "contributes"]
    link = min(roots, key=lambda b: b.link.start).link
    start, stop = min(b.reason.start for b in branches), max(b.reason.end for b in branches)
    reason = _cut(excerpt, start-excerpt.start, stop-excerpt.start)
    return event, link, reason, graph, anchor, marker


def resolve_declared_graph(excerpt, plan, *, proof, event=None, comparison=False):
    """Require one graph in context, including each link, polarity and attachment."""
    from .exhibit_graph_locator import candidates, component_slot
    statements = tuple(_statements(excerpt))
    component_reason = None
    if (comparison and event is None and not plan.window and plan.graph.event.endswith(".")
            and not any(occurrences(excerpt.text, keys(plan.graph.event)))):
        from .exhibit_inline_clause import inline_event
        event = inline_event(proof, excerpt, plan)
    if event is None and plan.window:
        locator, window = keys(plan.graph.event), keys(plan.window)
        if locator[:len(window)] == window and any(keys(s.text) == locator for s in statements):
            statement = locate(excerpt, plan.graph.event)
            # An excerpt boundary alone cannot prove a complete statement.
            statements = tuple(_statements(proof))
            if statement not in statements:
                raise ValueError("The whole component attribution must match a complete source statement")
            if _NEGATION.intersection(locator):
                raise ValueError("Negated statement cannot establish a component attribution")
            event, component_reason = component_slot(statement, plan)
    solution = failure = None
    for roles in candidates(excerpt, statements, plan, event=event):
        try:
            candidate = _solution(excerpt, statements, plan, roles, proof)
        except ValueError as exc:
            failure = exc
            continue
        if component_reason is not None and roles[plan.graph.selected] != component_reason:
            raise ValueError("Ambiguous component attribution outside the declared statement")
        if solution is not None:
            raise ValueError("Ambiguous causal evidence: multiple complete source graphs")
        solution = candidate
    if solution is None:
        raise failure or ValueError("No complete causal graph in the declared source context")
    return solution


def check_signed_focus(measure, anchor):
    """Do not let a trailing explanation or a shared boundary word select the change."""
    if not _inside(anchor, measure):
        raise ValueError("A signed focus must retain the subject of the selected reason")


def validate_graph(graph, excerpt, anchor, name=None):
    """Validate every branch, including siblings not on the selected path."""
    branches = graph.branches
    nodes = {b.node for b in branches}
    if not nodes or len(nodes) != len(branches) or min(nodes) < 1 or graph.selected not in nodes:
        raise ValueError("Missing or duplicate cause node")
    focus = graph.path(graph.selected)[-1]
    if not _inside(focus.reason, anchor):
        raise ValueError("The graph has lost its selected source anchor")
    if graph.origin == "declared" and focus.measure:
        check_signed_focus(focus.measure, anchor)
    contributors = {b.parent for b in branches if b.role == "contributes"}
    if 0 not in contributors:
        raise ValueError("A root change needs affirmative evidence as well as any offsets")
    seen = set()
    for branch in branches:
        path = graph.path(branch.node)
        if branch.role not in {"contributes", "offsets"} or branch.parent not in contributors:
            raise ValueError("An offset requires a contributing sibling under the same parent")
        if any(_overlap(branch.reason, other) for other in seen):
            raise ValueError("A source reason cannot be counted twice")
        seen.add(branch.reason)
        for ref in (branch.link, branch.reason, branch.measure):
            if ref and (not _inside(excerpt, ref) or
                        excerpt.text[ref.start-excerpt.start:ref.end-excerpt.start] != ref.text):
                raise ValueError("Detached causal evidence")
        if branch.measure and not _inside(branch.reason, branch.measure):
            raise ValueError("A branch measure must belong to its own reason")
        labels = [keys(b.measure.text) for b in path if b.measure]
        if name:
            labels.append(keys(name.text))
        if len(set(labels)) != len(labels):
            raise ValueError("Repeated measure in a causal chain")
