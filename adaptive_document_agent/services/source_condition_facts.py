"""Bind a time modifier to the event it qualifies inside one cited passage."""
from dataclasses import dataclass

from .claim_facts import Fact, Reference, Role, tokens
from .number_words import cardinal_claim_text

# Grammatical roles, independent of the document and the entities it discusses.
_TIME = frozenset("second minute hour day week month quarter year".split())
_RELATION = frozenset("before after during throughout following upon until since under within beyond".split())
_STOP = frozenset("and or but when once as while which that who is are was were has have had "
                  "of for with on in from to at by without".split()) | _RELATION
_COMPARISON = frozenset("change changes increase decrease decline growth reduction fall rise "
                        "improvement expansion extension delay difference".split())
_RESTRICT = frozenset("not never only unless except immediately shortly just approximately up".split())
_EVENT_BLOCKERS = (_STOP | _RESTRICT | _COMPARISON | _TIME
                   | {"no", "actual", "recorded", "reported", "historical", "prior", "last", "past"})
_DASHES = {"-", "‐", "‑"}


@dataclass(frozen=True)
class Condition:
    relation: tuple[str, ...]
    count: str
    unit: str
    subject: tuple[str, ...]


def accompanying_activity(owner: Fact, start: int, end: int) -> Reference | None:
    """Prove a terminal activity in a direct, qualitative feasibility question.

    The question supplies a complete subject and predicate before the adjunct.
    Require its distinct, full event name as a purpose in the question's own
    source. Do not infer any historical change, date or causal connection.
    """
    mention = owner.mention
    if (owner.role != Role.DECISION or not mention or mention.link not in {"name", "paraphrase"}
            or owner.relation not in {"feasibility_test", "risk_test", "decision_criterion"}
            or owner.subject_reference or owner.comparison
            or owner.text[:mention.start].strip().casefold() not in {"can", "could", "would", "will"}
            or owner.text[end:] not in {"?", "？"}
            or any(c.isdigit() for c in cardinal_claim_text(owner.text))):
        return None
    tail = tokens(owner.text[mention.end:end])
    if not 5 <= len(tail) <= 9 or tail[-1].start + mention.end != start:
        return None
    verb, quality, link, *activity = [t.value for t in tail]
    if (verb not in {"be", "remain", "stay"}
            or quality not in {"adequate", "available", "affordable", "feasible", "manageable",
                               "reliable", "sufficient", "sustainable", "viable"}
            or link not in {"alongside", "amid", "during", "throughout"}
            or activity[-1] not in _COMPARISON
            or any(not word.isalpha() or word in _EVENT_BLOCKERS for word in activity[:-1])):
        return None
    subject = [t.value for t in tokens(mention.text)]
    if subject and any(activity[i:i+len(subject)] == subject for i in range(len(activity))):
        return None
    found = None
    for source in owner.evidence:
        if not isinstance(source, Reference):
            continue
        words = [t for t in tokens(source.text) if t.value != "\n"]
        for i in range(len(words) - len(activity) + 1):
            j = i + len(activity)
            if [t.value for t in words[i:j]] != activity:
                continue
            if (found or i == 0 or words[i-1].value != "for"
                    or any(t.value in {"no", "not", "never", "except", "without"}
                           for t in words[max(0, i-5):i-1])
                    or (j < len(words) and words[j].value not in {".", ",", ";", "in", "at", "across"})):
                return None
            a, b = words[i-1].start, words[j-1].end
            found = Reference(source.page, source.start + a, source.start + b,
                              source.text[a:b], source.quote_index)
    return found


def hypothetical_event(owner, arguments, start, end):
    """Bind a terminal event name to the hypothetical input it qualifies.

    Only an exact multiword event in the argument's own evidence can supply
    context. A separate predicate, amount or date cannot inherit the role.
    """
    if owner.role != Role.DECISION or not owner.text.endswith(("?", "？")):
        return None
    mention = owner.mention
    anchors = []
    for arg in arguments:
        if arg.role != Role.OBJECTIVE or arg.relation != "hypothetical_input":
            continue
        if arg.predicate:
            arg.validate_predicate(owner)
            if mention.end <= arg.start < arg.end < start:
                anchors.append((arg.end, arg))
        elif arg.subject == mention.text and mention.start <= arg.start < arg.end <= mention.end:
            anchors.append((mention.end, arg))
    if not anchors or start <= mention.end:
        return None
    # The terminal condition belongs only to the last linked input. A later
    # action cannot inherit that input's proof, even for the same subject.
    boundary = max(pos for pos, _ in anchors)
    inputs = [arg for pos, arg in anchors if pos == boundary]
    if len(inputs) != 1 or any(arg.end > boundary for arg in arguments):
        return None
    tail = tokens(owner.text[boundary:-1])
    if (len(tail) < 3 or tail[0].value not in _RELATION or tail[-1].value not in _COMPARISON
            or (tail[-1].start + boundary, tail[-1].end + boundary) != (start, end)
            or any(not t.value.isalpha() or t.value in _STOP | _RESTRICT for t in tail[1:])):
        return None
    phrase = [t.value for t in tail[1:]]
    matches = []
    for proof in inputs[0].evidence:
        if proof not in owner.evidence:
            continue
        words = [t for t in tokens(proof.text) if t.value != "\n"]
        for i in range(len(words) - len(phrase) + 1):
            if [t.value for t in words[i:i+len(phrase)]] == phrase:
                a, b = words[i].start, words[i+len(phrase)-1].end
                matches.append(Reference(proof.page, proof.start + a, proof.start + b, proof.text[a:b]))
    return matches[0] if len(matches) == 1 else None


def _terms(text):
    """Yield the small numeric span and its full attribution window separately."""
    sequence = tokens(text)
    words = [t.value for t in sequence]
    for i in range(2, len(words) - 2):
        if words[i+1] not in _DASHES or words[i+2] not in _TIME:
            continue
        if sequence[i].end != sequence[i+1].start or sequence[i+1].end != sequence[i+2].start:
            continue
        number = cardinal_claim_text(words[i])
        if not number.isdecimal() or not number.strip("0"):
            continue
        # Capture every qualifier from the governing preposition. Never drop
        # a comparator, sign, negative, entity or an earlier part of a range.
        left = i - 1
        while left >= 0 and words[left].isalpha() and words[left] not in _STOP:
            left -= 1
        if left < 0 or words[left] not in _RELATION or i - left > 7:
            continue
        while left and words[left-1] in _RESTRICT:
            left -= 1
        right = i + 3
        while right < len(words):
            word = words[right]
            if (not word.isalpha() or word in _STOP or
                    (right > i + 3 and word.endswith(("ed", "ing")))):
                break
            right += 1
        subject = words[i+3:right]
        if not subject or len(subject) > 6 or _COMPARISON.intersection(subject):
            continue
        # The duration already supplies the time dimension. A trailing neutral
        # classifier can be omitted but never the entity or another qualifier.
        if len(subject) > 1 and subject[-1] in {"term", "period"}:
            subject = subject[:-1]
        key = Condition(tuple(words[left:i]), number, words[i+2], tuple(subject))
        yield key, sequence[i].start, sequence[i+2].end, sequence[left].start, sequence[right-1].end


def source_conditions(description, quotes) -> tuple[Fact, ...]:
    """Match per quote, never by joining sources or by searching a whole page."""
    requested = list(_terms(description))
    if not requested:
        return ()
    cited = {}
    for index, quote in enumerate(quotes):
        for identity, _, _, start, end in _terms(quote.text):
            cited.setdefault(identity, []).append(
                Reference(quote.page, start, end, quote.text[start:end], index))
    return tuple(Fact(Role.CONDITION, start, end, description[start:end],
                      tuple(cited[key]), scope=" ".join(key.relation + key.subject))
                 for key, start, end, _, _ in requested if key in cited)
