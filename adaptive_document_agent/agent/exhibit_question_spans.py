"""Corroborate local question spans without changing the submitted prose."""
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from adaptive_document_agent.services.noun_forms import regular_singular
from adaptive_document_agent.services.number_words import cardinal_claim_text


_MODAL = re.compile(r"(?i)(?:can|could|would|should|may|might|will)\s+(?:the\s+)?")
_ENDED = re.compile(
    r"(?i)\b(?P<count>[a-z]+|\d+) months? ended "
    r"(?:[a-z]+ \d{1,2},? |\d{1,2} [a-z]+ )(?:19|20)\d{2}\b"
)


def _literal(text, name):
    return re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", text, re.I)


def _direct(text, start):
    return (_MODAL.fullmatch(text[:start]) and text.endswith("?")
            and not re.search(r"[.!?;。！？；\n]", text[:-1]))


def compound_name(test, owner):
    """A cited plural may be written as a singular attributive compound.

    Require the exact compound in the semantic subject and at the start
    of a declared phrase in the question. Its own cited passage must
    supply the plural. Never search for an alias or change any reader text.
    """
    wording = test.wording
    name = wording.mention
    if wording.link != "name" or not re.fullmatch(r"[A-Za-z]+(?: [A-Za-z]+)+", name):
        return None
    parts = name.split()
    singular = regular_singular(parts[-1])
    if not singular:
        return None
    prefix = r"[ -]".join(map(re.escape, parts[:-1]))
    pattern = rf"(?<![\w-]){prefix}[ -](?:{re.escape(singular)}|{re.escape(parts[-1])})(?![\w-])"
    matches = list(re.finditer(pattern, owner.text, re.I))
    if len(matches) != 1:
        return None
    hit, = matches
    if (not _direct(owner.text, hit.start()) or not hit[0].casefold().endswith("-" + singular.casefold())
            or not _literal(owner.subject, hit[0])):
        return None
    supports = [a for a in test.arguments if hasattr(a, "phrase")
                and a.phrase.startswith(hit[0] + " ") and owner.text.startswith(a.phrase, hit.start())
                and _literal(a.phrase[len(hit[0]):], a.term)]
    if len(supports) != 1:
        return None
    arg, = supports
    if any(owner.owns(arg.passage, proof) and _literal(" ".join(proof.text.split()), name)
           for proof in owner.evidence):
        return hit[0]
    return None


def direct_predicate(owner, arg):
    """An isolated predicate can refer only to the immediately adjacent subject."""
    if (not owner.mention or owner.comparison or arg.role != "intended_outcome"
            or getattr(arg, "phrase", None) != arg.term or not arg.term.isalpha()
            or not _direct(owner.text, owner.mention.start)):
        return False
    tail = owner.text[owner.mention.end:]
    return bool(re.match(r"\s+" + re.escape(arg.term) +
                         r"(?=\?|\s+(?:as|if|when|while|with|without|despite|unless)\b)", tail, re.I))


def _paired_windows(proof, name, count):
    """Check the same named measure and matching calendar endpoints in one sentence."""
    from .operating_evidence import _sentences
    for sentence in _sentences(proof.text):
        text = " ".join(sentence.text.split())
        windows = list(_ENDED.finditer(text))
        if (len(windows) != 2 or not _literal(text[:windows[0].start()], name)
                or any(cardinal_claim_text(w["count"]) != count for w in windows)):
            continue
        dates = set().union(*(literal_calendar_dates(w[0]) for w in windows))
        if len(dates) == 2 and len({d[4:] for d in dates}) == 1:
            return True
    return False


def repeated_window(test, owner, proofs):
    """Distinguish recurrence of a named reporting window from a quantified target.

    This only checks admission of a prospective argument. The full count,
    phrase, passage and offsets remain visible to subsequent claim checks.
    """
    if (not owner.mention or not _direct(owner.text, owner.mention.start)
            or any(c.isdigit() for c in owner.text)):
        return False
    for arg in test.arguments:
        if arg.role != "hypothetical_input" or not getattr(arg, "phrase", None):
            continue
        match = re.fullmatch(r"(?:another|a (?:similar|comparable|repeated|further)) "
                             r"(?P<window>(?P<count>[a-z]+)-month) " + re.escape(arg.term), arg.phrase, re.I)
        if not match or not _literal(owner.subject, match["window"]):
            continue
        count = cardinal_claim_text(match["count"])
        if not count.isdigit() or not 1 <= int(count) <= 12:
            continue
        start = owner.text.find(arg.phrase)
        if start < owner.mention.end or start != owner.text.rfind(arg.phrase):
            continue
        rest = owner.text[:start] + " " + owner.text[start+len(arg.phrase):]
        if any(c.isdigit() for c in cardinal_claim_text(rest + " " + arg.term)):
            continue
        proof = proofs.get(arg.passage)
        if (proof and owner.owns(arg.passage, proof)
                and _paired_windows(proof, owner.mention.text, count)):
            return True
    return False
