"""Distribute a fixed review window across distinct measures and source evidence."""
from collections import deque


def _by_source(rows):
    """Alternate physical sources, retaining stable priority within each source."""
    groups = {}
    for pages, candidate in rows:
        groups.setdefault(pages, deque()).append(candidate)
    active = deque(groups.values())
    while active:
        group = active.popleft()
        yield group.popleft()
        if group:
            active.append(group)


def review_window(candidates, index, priority, maximum):
    """Limit transport only. A place in this window never grants a semantic vote."""
    if maximum <= 0:
        return []
    if len(candidates) <= maximum:
        return sorted(candidates, key=priority, reverse=True)

    def order(candidate):
        # When the inputs tie, prefer a direct comparison to transformations
        # of the same values that may need additional assumptions.
        *support, identifier = priority(candidate)
        direct = candidate.analysis_type in {'absolute_change', 'compare_categories'}
        return *support, direct, identifier

    measures, evidence = set(), set()
    first, additional, variants, incomplete = [], [], [], []
    for candidate in sorted(candidates, key=order, reverse=True):
        observations = [index.get(key) for key in candidate.observation_ids]
        valid = [o for o in observations if o and o.value is not None]
        if (len(valid) < 2 or len(valid) != len(observations)
                or sum(o.confidence for o in valid) / len(valid) < .35):
            incomplete.append(candidate)
            continue
        pages = tuple(sorted({e.page for o in valid for e in o.evidence}))
        measure = (candidate.metric or candidate.id).casefold()
        inputs = measure, tuple(sorted(candidate.dimensions)), tuple(sorted(candidate.observation_ids))
        if measure not in measures:
            first.append((pages, candidate))
        elif inputs not in evidence:
            additional.append((pages, candidate))
        else:
            variants.append(candidate)
        measures.add(measure)
        evidence.add(inputs)

    bounded = []
    for tier in (_by_source(first), _by_source(additional), variants, incomplete):
        for candidate in tier:
            bounded.append(candidate)
            if len(bounded) == maximum:
                return bounded
    return bounded
