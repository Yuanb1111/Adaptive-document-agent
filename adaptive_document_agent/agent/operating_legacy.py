"""Recover a unique activity anchor from older reported_cause declarations.

The old schema supplied one mention. It could name the affected measure or
the cause. Only the latter can license reordering of the surrounding prose.
New operating_cause declarations supply both anchors and never use this path.
"""
from adaptive_document_agent.services.claim_facts import tokens
from .chart_operating_timing import _BOUNDARY, _cause_parts, _terms
from .operating_evidence import _literal, _span


# Compatibility keys for changes already asserted in old copy. No direction
# or reporting date is inferred from the order or sign of the displayed rows.
_MOVEMENT = {word: key for key, words in (
    ("down", "lower decrease decreased decreasing reducing reduced reduction decline declined fell"),
    ("up", "higher increase increased increasing rise rose growth grew"),
) for word in words.split()}


def _moves(text):
    return [_MOVEMENT[t.value] for t in tokens(text) if t.value in _MOVEMENT]


def _subject(text, label):
    """Require all substantive tokens of the declared measure, in order."""
    wanted = [t for t in tokens(label) if _terms(t.value) and t.value not in _MOVEMENT]
    if not wanted:
        return _literal(text, label) if not label.isascii() else None
    return _literal(text, label[wanted[0].start:wanted[-1].end])


def _activity(text):
    for token in tokens(text):
        word = token.value
        if word in {"a", "an", "the", "our", "its"}:
            continue
        if word in _MOVEMENT:
            yield _MOVEMENT[word]
        elif word == "using":
            yield "with"
        else:
            yield word.removesuffix("s") if len(word) > 4 and not word.endswith("ss") else word


def _compatible_activity(claim, source):
    if source == claim and source:
        return True
    if not _terms(source):
        return False
    original, visible = list(_activity(source)), list(_activity(claim))
    if original == visible:
        return True
    # One nominal compression as in "orders from distributors" -> "distributor orders".
    # Preserve direction, all modifiers and every subsequent argument in order.
    return any(visible == original[:i-1] + [original[i+1], original[i-1]] + original[i+2:]
               for i in range(1, len(original)-1) if original[i] in {"from", "with"})


def recover_spans(fact, sentence, time):
    """Only the cited sentence can establish the causal relation and its owner."""
    normalized = " ".join(_BOUNDARY.split(sentence.text)[0].casefold().split())
    parts = _cause_parts(normalized, time.text.casefold())
    if not parts:
        return None
    prefix, disclosed, _ = parts
    cause = _literal(sentence.text, disclosed)
    if not cause:
        return None
    subject = _subject(sentence.text[:cause.start], fact.subject)
    if not subject or not _subject(fact.text, fact.subject):
        return None
    if _moves(fact.subject) and _moves(fact.subject) != _moves(prefix):
        return None
    mention = fact.mention
    if _subject(mention.text, fact.subject):
        # Here the single authored mention already belongs to the measure.
        # With no second anchor require a literal, locally attributed activity.
        clauses = [s for s in _BOUNDARY.split(fact.text) if time.text in s]
        if len(clauses) != 1:
            return None
        wording = _cause_parts(" ".join(clauses[0].casefold().split()), time.text.casefold())
        if not wording or not _compatible_activity(wording[1], disclosed):
            return None
        activity = _literal(fact.text, wording[1])
    else:
        if mention.link != "paraphrase" or mention.start >= time.start:
            return None
        stop = min(time.start, mention.end)
        terms = tokens(fact.text[mention.start:stop])
        while terms and terms[-1].value in {"in", "the", "during", "throughout"}:
            terms.pop()
        if not terms:
            return None
        activity = _span(fact.text, mention.start, mention.start + terms[-1].end)
        if not _compatible_activity(activity.text, disclosed):
            return None
    if (not activity or _moves(fact.text[:activity.start]) != _moves(prefix)
            or _moves(fact.text[activity.end:time.start])):
        return None
    return subject, cause, activity
