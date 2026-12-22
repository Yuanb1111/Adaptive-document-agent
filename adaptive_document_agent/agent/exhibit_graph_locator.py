"""Join literal graph roles by physical position before requiring uniqueness."""
from collections import defaultdict
import re

from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words

from .change_evidence import _cut, direction_of
from .exhibit_causality import locate


def _locations(source, phrase):
    return tuple(original(source, part) for part in occurrences(source.text, keys(phrase)))


def _contains(parent, child):
    return parent.start <= child.start and child.end <= parent.end


def _overlaps(left, right):
    return left.start < right.end and right.start < left.end


def component_slot(statement, plan):
    """Prove a separately delimited component inside a whole-statement locator.

    The author names the component, sign, window, link and reason. Require a
    single literal slot for each, with no intervening qualifiers. The normal
    comparison checks still bind dates, amount, currency and displayed rows.
    """
    if len(plan.graph.branches) != 1 or keys(plan.source_subject) != keys(plan.display_subject):
        raise ValueError("A whole comparison requires one independently named component attribution")
    branch, = plan.graph.branches
    window = locate(statement, plan.window)
    subject = locate(statement, plan.source_subject)
    link = locate(statement, branch.link)
    reason = locate(statement, branch.reason)
    if _overlaps(link, reason):
        raise ValueError("Component attribution link and reason overlap in the source")
    text = statement.text
    if (window.start != statement.start or not window.end < subject.start < subject.end <= link.start
            or not link.end <= reason.start or text[subject.end-statement.start:link.start-statement.start].strip()
            or text[link.end-statement.start:reason.start-statement.start].strip()
            or text[reason.end-statement.start:].strip() not in {"", ".", "。"}):
        raise ValueError("The component, link and reason must form one direct attribution after the dated window")
    prefix = text[:subject.start-statement.start]
    # A clause boundary prevents taking a delta from an enclosing change
    # or starting inside a different, qualified assertion.
    start = max(prefix.rfind(c) for c in ";；:：") + 1
    clause = prefix[start:]
    tokens = words(clause)
    markers = [i for i, t in enumerate(tokens) if direction_of(t.value)]
    if start < window.end-statement.start or len(markers) != 1:
        raise ValueError("Expected one separately bounded component delta")
    i, = markers
    if (direction_of(tokens[i].value) != plan.direction or i+3 >= len(tokens)
            or tokens[i+1].value != "of" or tokens[-1].value != "in"
            or not _MONEY_QUANTITY.fullmatch(clause[tokens[i+2].start:tokens[-2].end])):
        raise ValueError("The stated change amount must belong to the named component")
    if i and tokens[i-1].value in {"a", "an", "the"}:
        i -= 1
    if not re.fullmatch(r"\s*(?:and\s+)?(?:\((?:\d+|[a-z]|[ivxlcdm]+)\)\s*)?", clause[:tokens[i].start], re.I):
        raise ValueError("Unexpected qualifier before the component delta")
    return _cut(statement, start+tokens[i].start, subject.end-statement.start), reason


def _parents_first(items, domains):
    """Smallest eligible domain first. Never assign a child without its parent."""
    assigned = {0}
    while len(assigned) <= len(items):
        ready = [b for b in items if b.node not in assigned and b.parent in assigned]
        if not ready:
            raise ValueError("Unknown or cyclic graph parent")
        item = min(ready, key=lambda branch: len(domains[branch.node]))
        yield item
        assigned.add(item.node)


def candidates(excerpt, statements, plan, *, event=None):
    """Return complete assignments, never the first textual occurrence of a reason.

    The caller still checks the full graph and requires exactly one solution.
    Bound search even for adversarial inputs with many identical phrases.
    """
    declaration = plan.graph
    items = declaration.branches
    nodes = {b.node for b in items}
    if len(nodes) != len(items) or declaration.selected not in nodes:
        raise ValueError("Missing selected node or duplicate node ID")
    roots = (event,) if event else _locations(excerpt, declaration.event)
    domains = defaultdict(list)
    for item in items:
        for hit in _locations(excerpt, item.reason):
            # A reason and its link must be in a single statement. A parent
            # can have several children with the same link.
            for statement in statements:
                if _contains(statement, hit) and any(occurrences(statement.text, keys(item.link))):
                    domains[item.node].append((statement, hit))
                    break
        if not domains[item.node]:
            raise ValueError("No source statement owns the declared reason and its link")
    order = tuple(_parents_first(items, domains))
    available = 8192

    def extend(assigned, depth):
        nonlocal available
        if depth == len(order):
            yield dict(assigned)
            return
        item = order[depth]
        parent = assigned[item.parent]
        for statement, reason in domains[item.node]:
            available -= 1
            if available < 0:
                raise ValueError("Too many candidate positions for a unique causal graph")
            if item.parent and not _contains(statement, parent):
                continue
            if not item.parent and statement.end <= parent.start:
                continue
            if any(_overlaps(other, reason) for other in assigned.values()):
                continue
            assigned[item.node] = reason
            yield from extend(assigned, depth + 1)
            del assigned[item.node]

    for root in roots:
        yield from extend({0: root}, 0)
