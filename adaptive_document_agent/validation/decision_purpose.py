"""Apply verified writer bindings, retaining conservative checks for legacy free text.

Verified narrative positions take precedence. Only old, unstructured
copy still needs to identify resource objectives from surrounding words.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from adaptive_document_agent.services.claim_facts import BoundNarrative, Fact

_NOMINAL = frozenset("growth expansion improvement recovery".split())
_MODAL = frozenset("can could will would may might".split())
_DIRECT = frozenset("support sustain finance fund enable facilitate".split())
_PREPOSITION = {
    "in": frozenset("invest investing investment investments".split()),
    "on": frozenset("spend spending expenditure".split()),
    "for": frozenset("funding funds spending resources budget capital expenditure".split()),
    "to": frozenset("allocate allocating commit committing devote devoting".split()),
}
_SEPARATOR = frozenset({"!", "?", ".", ";", "\n", "—", "–", "but", "yet", "however", "whereas",
                        "although", "though"})
_COORD = frozenset({"and", "or", "while", "whilst", "as"})
_RESULT = frozenset("rose fell increased decreased grew declined expanded contracted improved deteriorated "
                    "reported showed recorded achieved realized recovered was were had".split())
_HISTORICAL = _RESULT | frozenset(
    "actual previous past prior historical historically observed last recent year quarter month "
    "annual interim cumulative reported earlier sequential compared versus since from between".split())
_LINK = frozenset("of in on by at during per after before than over to under as with which that".split())
_CLASSIFIER = frozenset("plans projects needs requirements initiatives objectives targets".split())


def _end(words, first):
    """Find the next independent predicate without splitting a coordinated object."""
    for i in range(first, len(words)):
        if words[i] in _SEPARATOR:
            return i
        if words[i] in _COORD:
            j = i + 1
            while j < len(words) and words[j].isalpha() and words[j] not in _COORD | _SEPARATOR:
                if words[j] in _RESULT and j > i + 1:
                    return i
                j += 1
    return len(words)


def _object_start(words, first, end):
    """The last governing allocation owns its own object, including after a subclause."""
    modal = next((i for i in range(first, end) if words[i] in _MODAL), None)
    start = None
    for i in range(first + 1, end):
        word = words[i]
        if (word in _DIRECT or word.endswith('s') and word[:-1] in _DIRECT) and (
                modal is None or i == modal + 1):
            start = i + 1
        elif modal is not None and i > modal and word in _PREPOSITION:
            head = i - 2 if word == "to" and words[i-1] in {"funds", "resources", "capital"} else i - 1
            if head > modal and words[head] in _PREPOSITION[word]:
                start = i + 1
    return start


def _objectives(words, start, end):
    """Only mark bare goals or explicit goal classifiers, never measured outcomes."""
    found = []
    for i in range(start, end):
        word = words[i]
        if word == "without" and words[i+1:i+3] in (["relying", "on"], ["depending", "on"], ["drawing", "on"]):
            break
        if word in _LINK or word in _MODAL or word in _RESULT:
            return []
        if word in _NOMINAL:
            # A base noun can stand alone, be coordinated with another
            # activity, or modify a plan. A metric-qualified trend is ambiguous.
            if i > start and words[i-1] not in {"and", "or", ",", "planned", "future", "business",
                                               "network", "service", "operational", "capacity", "market"}:
                return []
            if i+1 < end and words[i+1] not in _CLASSIFIER | {",", "and", "or", "without"}:
                return []
            found.append(i)
    return found


def objective_facts(text: str) -> tuple[Fact, ...]:
    if not any(word in text.casefold() for word in _NOMINAL):
        return ()
    from adaptive_document_agent.services.claim_facts import Fact, Role, tokens
    from adaptive_document_agent.services.number_words import cardinal_claim_text

    sequence = tokens(text)
    words = [token.value for token in sequence]
    found = {}
    for index, marker in enumerate(words):
        if marker not in {"whether", "if"}:
            continue
        first = index + 1
        end = _end(words, first)
        region = words[first:end]
        if (_HISTORICAL.intersection(region) or any(not w.isalpha() and w not in {",", "-", "’", "'"}
                                                   for w in region)):
            continue
        start = _object_start(words, first, end)
        if start is None or start >= end:
            continue
        if any(c.isdigit() for c in cardinal_claim_text(" ".join(region))):
            continue
        for position in _objectives(words, start, end):
            token = sequence[position]
            found[position] = Fact(Role.OBJECTIVE, token.start, token.end, text[token.start:token.end],
                                   scope=text[sequence[index].start:sequence[start-1].end])
    return tuple(found.values())


def purpose_spans(text: str) -> set[tuple[int, int]]:
    return {(f.start, f.end) for f in objective_facts(text)}


def mask_purpose_nouns(text: str, *, judgment: str | BoundNarrative | None = None) -> str:
    # The services package also exposes the QA reporter, which imports ClaimValidator.
    from adaptive_document_agent.services.claim_facts import BoundNarrative, Role, validation_view

    if isinstance(judgment, BoundNarrative):
        return judgment.direction_view(text)
    if judgment is None:
        return validation_view(text, objective_facts(text), Role.OBJECTIVE)
    if not judgment or not (text == judgment or text.startswith(judgment + " ")):
        return text
    # Never extend a goal into the limitation, a printed caption or an
    # identical word inside another claim. Recompute on exact field text.
    return validation_view(text, objective_facts(judgment), Role.OBJECTIVE)
