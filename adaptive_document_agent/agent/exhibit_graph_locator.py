"""Join literal graph roles by physical position before requiring uniqueness."""
from collections import defaultdict

from adaptive_document_agent.services.relation_spans import keys, occurrences, original


def _locations(source, phrase):
    return tuple(original(source, part) for part in occurrences(source.text, keys(phrase)))


def _contains(parent, child):
    return parent.start <= child.start and child.end <= parent.end


def _overlaps(left, right):
    return left.start < right.end and right.start < left.end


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
