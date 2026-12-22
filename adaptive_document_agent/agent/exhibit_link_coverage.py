"""Check explicit attributions against the original statements of a bare comparison."""
from adaptive_document_agent.services.relation_spans import keys, words

from .exhibit_causality import _direction_kind, _link_positions, _statements
from .exhibit_continuation import COUNTERWEIGHTS, _adjacent


def _resumed(statement, marker):
    """Only a directly resumed change can extend coverage beyond the last quoted statement."""
    terms = keys(statement.text)
    if len(terms) < 3 or terms[0] not in {"this", "it", "these", "those", "the"}:
        return False
    if _direction_kind(terms[1]) == _direction_kind(marker.text.casefold()):
        terms = terms[1:]
    elif terms[0] == "the":
        return False
    return terms[1] in {"was", "were", "is", "are"}


def verify_link_coverage(causal, proof):
    """Detect omitted links without assigning parents or inventing missing causes."""
    if causal.graph.origin != "declared":
        return
    links = {branch.link for branch in causal.graph.branches}
    # Siblings may share a source link. Its last token identifies the same
    # physical connector even when an optional leading adverb was not quoted.
    covered = set()
    for link in links:
        markers = list(_link_positions(link.text))
        if len(markers) > 1:
            raise ValueError("One declared link cannot absorb multiple source attributions")
        if markers:
            covered.add(link.start + markers[0][1])

    # The excerpt may stop in the middle of an explanation. Use the original
    # statement, leaving independent movements elsewhere in the passage alone.
    roles = (causal.event, *links)
    offsets = {branch.link for branch in causal.graph.branches if branch.role == "offsets"}
    previous = None
    for statement in _statements(proof):
        declared = any(statement.start <= role.start < statement.end for role in roles)
        if not declared and not (previous and _adjacent(proof, previous, statement)
                                 and _resumed(statement, causal.marker)):
            previous = None
            continue
        previous = statement
        for _, stop in _link_positions(statement.text):
            if statement.start + stop not in covered:
                raise ValueError("An explicit attribution is missing from the declared comparison")
        for token in words(statement.text):
            if token.value in COUNTERWEIGHTS and not any(
                    link.start <= statement.start + token.start < link.end for link in offsets):
                raise ValueError("An explicit offset is missing from the declared comparison")
