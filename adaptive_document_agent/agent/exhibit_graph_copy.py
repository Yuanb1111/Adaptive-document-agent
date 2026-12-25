"""Compose a verified graph without letting copy edits reparent a reason or reverse an offset."""
from collections import defaultdict

from pydantic import Field

from adaptive_document_agent.services.claim_facts import Reference
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.relation_spans import keys, occurrences

from .chart_operating_timing import _terms
from .exhibit_causality import locate, qualitative_parts
from .exhibit_graph import check_signed_focus


class BranchPhrase(StrictStructuredOutput):
    node: int = Field(ge=1)
    phrase: str | None = Field(min_length=1, max_length=360)


def _clean(text):
    return " ".join(text.split()).strip(" ,.;，。；")


def qualitative_text(text):
    """Use the same projection for declared and published source locators."""
    parts = qualitative_parts(Reference(0, 0, len(text), text))
    return " ".join(_clean(part.text) for part in parts)


def _join(items):
    if len(items) < 3:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def _compose(branches, phrases):
    children = defaultdict(list)
    for branch in branches:
        children[branch.parent].append(branch)

    visited = set()

    def group(parent):
        positive, negative = [], defaultdict(list)
        for child in children[parent]:
            if child.node in visited:
                raise ValueError("A cause cannot appear twice in the visible graph")
            visited.add(child.node)
            phrase = phrases[child.node]
            if children[child.node]:
                phrase += " (due to " + group(child.node) + ")"
            if child.role == "offsets":
                terms = keys(child.link if isinstance(child.link, str) else child.link.text)
                extent = ("partly " if {"partly", "partially"}.intersection(terms) else
                          "fully " if {"fully", "entirely"}.intersection(terms) else "")
                negative[extent].append(phrase)
            else:
                positive.append(phrase)
        if not positive:
            raise ValueError("An offset cannot be the sole reason for a change")
        return _join(positive) + "".join(f", {extent}offset by {_join(group)}"
                                        for extent, group in negative.items())

    body = group(0)
    if len(visited) != len(branches):
        raise ValueError("Disconnected reason in the visible graph")
    return body + "."


def _signed(branch, name):
    article = "an" if branch.direction == "increase" else "a"
    return f"{article} {branch.direction} in {name}"


def graph_length_options(graph, openings):
    """Price the actual connectors and signed labels before the writer chooses detail."""
    branches = graph.branches
    phrases = {
        b.node: _signed(b, _clean(b.measure)) if b.direction and b.measure else qualitative_text(b.reason)
        for b in branches
    }
    full = len(_compose(branches, phrases))
    # Reserve the reporting verb, subject, emphasis, link and separating spaces.
    opening = max(len(o["opening"]) + len(" primarily ") + len(link) + 1
                  for o in openings.values() for link in o["links"])
    budget = min(580, 600 - opening)
    if full <= budget:
        return None
    info = dict(reason_budget=budget, full_phrases_length=full)
    # Keep every first-level item. Nested offsets need a positive sibling, and
    # the entire path to each offset and to the writer's focus must survive.
    parents = {b.node: b.parent for b in branches}
    groups = {0, *(b.parent for b in branches if b.role == "offsets")}
    keep = {graph.selected, *(b.node for b in branches if b.parent in groups)}
    for node in tuple(keep):
        while parents[node] and parents[node] not in keep:
            node = parents[node]
            keep.add(node)
    if len(keep) < len(branches):
        roots = [b for b in branches if b.node in keep]
        info["compact_option"] = dict(
            null_nodes=[b.node for b in branches if b.node not in keep],
            reason_length=len("factors including " + _compose(roots, phrases)),
        )
    return info


def project_phrases(declaration, phrases, anchor):
    """Author picks the qualitative spans and order. Edge signs and nesting are immutable."""
    by_id = {b.node: b for b in declaration.branches}
    selected = [p.node for p in phrases]
    if (len(declaration.branches) != len(by_id) or declaration.selected not in by_id
            or len(selected) != len(by_id) or set(selected) != set(by_id)):
        raise ValueError("Expected exactly one phrase per verified branch")
    rendered = {}
    for part in phrases:
        branch = by_id[part.node]
        if part.phrase is None:
            if branch.role == "offsets" or part.node == declaration.selected:
                raise ValueError("Cannot omit a counterweight or the selected reason")
            continue
        phrase = _clean(part.phrase)
        if not phrase or not any(c.isalpha() for c in phrase) or any(c.isdigit() for c in phrase):
            raise ValueError("Branch copy needs qualitative source evidence")
        if branch.direction:
            if not branch.measure or keys(phrase) != keys(qualitative_text(branch.measure)):
                raise ValueError("The signed branch must keep its own measure")
            if part.node == declaration.selected:
                reason = Reference(0, 0, len(branch.reason), branch.reason)
                check_signed_focus(locate(reason, branch.measure), locate(reason, anchor))
            rendered[part.node] = _signed(branch, phrase)
        else:
            focused = part.node == declaration.selected
            if (len(list(occurrences(qualitative_text(branch.reason), keys(phrase)))) != 1
                    or not _terms(phrase.casefold())
                    or (focused and not any(occurrences(phrase, keys(qualitative_text(anchor)))))):
                raise ValueError("A branch phrase lost its own source or selected anchor")
            rendered[part.node] = phrase
    visible = [by_id[n] for n in selected if n in rendered]
    if any(b.parent and b.parent not in rendered for b in visible):
        raise ValueError("A displayed cause cannot lose its parent")
    prefix = "factors including " if len(visible) < len(by_id) else ""
    return prefix + _compose(visible, rendered)


def archived_reason(causal):
    """Old wires have no per-node slots. Keep roots and every ancestor on the selected path."""
    graph = causal.graph
    path = graph.path(graph.selected)
    if graph.origin != "legacy" or len(path) == len(graph.branches):
        return None
    ancestors = {b.node for b in path[:-1]}
    branches = [b for b in graph.branches if not b.parent or b.parent in ancestors]
    phrases = {}
    for branch in branches:
        if branch.direction and branch.measure:
            phrase = _signed(branch, _clean(branch.measure.text))
        elif branch.node == graph.selected:
            phrase = " ".join(_clean(p.text) for p in causal.anchor_parts())
        else:
            phrase = _clean(branch.reason.text)
        phrases[branch.node] = phrase
    full = _compose(branches, phrases)
    if len(full) + len(causal.subject.text) + 48 <= 600:
        return full
    # Only the selected path was nominated for copy on archived wires. Keep its
    # context and counterweights, explicitly marking a non-exhaustive account.
    root = path[0]
    support = next(b for b in branches if not b.parent and b.role == "contributes")
    keep = {b.node for b in path}
    if root.role == "offsets":
        keep.add(support.node)
    subset = [b for b in branches if b.node in keep or b.role == "offsets"]
    return "factors including " + _compose(subset, phrases)
