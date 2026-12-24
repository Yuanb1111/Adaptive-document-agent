"""Bind a nominal change to a single explicit, dated comparison in a limitation."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from adaptive_document_agent.services.claim_facts import Fact, Reference, Role
from adaptive_document_agent.services.number_words import cardinal_claim_text


_SEP = r"(?:\s+|[-‐‑])"
_NAME = re.compile(
    rf"(?:the\s+|an?\s+)?(?P<scope>interim|annual)\s+"
    rf"(?P<name>[a-z]+(?:{_SEP}[a-z]+){{0,6}})\s+(?P<change>increase|decrease)", re.I)
_NUMBER = r"(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?"
_DATE = r"(?:[a-z]+\.?\s+\d{1,2},?|\d{1,2}\s+[a-z]+\.?)\s+\d{4}"


def _level(key: str) -> str:
    return (
        rf"(?P<unit{key}>(?-i:[A-Z]{{3}}|[A-Z]{{0,3}}[$€£¥]))?\s*"
        rf"(?P<amount{key}>{_NUMBER})(?:\s*(?P<scale{key}>%|[a-z]+))?\s+for\s+the\s+"
        rf"(?:year|(?P<count{key}>[a-z]+|\d{{1,2}})\s+months?)\s+ended\s+"
        rf"(?P<date{key}>{_DATE})"
    )


_COMPARISON = (
    rf"(?P<change>increase|decrease)d(?:\s+by\s+{_NUMBER}%)?\s+from\s+"
    + _level("a") + r"\s+to\s+" + _level("b") + r"(?=[,.;]|\s*$)"
)


def _endpoint(event, key):
    days = literal_calendar_dates(event["date" + key])
    duration = event["count" + key]
    months = cardinal_claim_text(duration) if duration else "12"
    if len(days) != 1 or not re.fullmatch(r"[1-9]|1[0-2]", months):
        return None
    return (date.fromisoformat(next(iter(days))), int(months), event["unit" + key],
            event["scale" + key], Decimal(event["amount" + key].replace(",", "")))


def _agrees(event, change) -> bool | None:
    """Exclude a different reporting basis. Conflicting comparable events block proof."""
    left, right = _endpoint(event, "a"), _endpoint(event, "b")
    if not left or not right or left[1:4] != right[1:4]:
        return False
    if (left[1] == 12) != (change["scope"].lower() == "annual"):
        return None
    before, after = left[0], right[0]
    if after.year != before.year + 1 or (before.month, before.day) != (after.month, after.day):
        return False
    verb = event["change"].lower()
    return (verb == change["change"].lower() and left[-1] != right[-1]
            and (right[-1] > left[-1]) == (verb == "increase"))


def reported_change(owner: Fact, start: int, end: int) -> Reference | None:
    """Prove the visible noun, never an extra predicate, a figure or a measured row.

    The declared topic may add an assessment. Only its named measure and scope
    identify the subject. The direction must come from both the literal verb
    and the two like-for-like amounts in the same original sentence.
    """
    mention = owner.mention
    if owner.role != Role.LIMITATION or mention.link not in {"name", "paraphrase"}:
        return None
    change = _NAME.fullmatch(mention.text)
    if not change or change.span("change") != (start - mention.start, end - mention.start):
        return None
    parts = re.split(_SEP, change["name"].lower())
    subject = re.split(_SEP, owner.subject.lower())
    identity = [change["scope"].lower(), *parts]
    if subject != identity and not (
        subject[:-1] == identity and subject[-1] in {
            change["change"].lower(), "change", "movement", "trend", "performance",
            "improvement", "deterioration",
        }
    ):
        return None
    # Never match a suffix of a different measure or skip intervening qualifiers.
    pattern = re.compile(
        r"(?:^|(?<=[.!?]))\s*(?:(?:however|conversely|meanwhile),\s+)?"
        r"(?:(?:the|our)\s+)?(?P<event>" + _SEP.join(map(re.escape, parts))
        + r"\s+" + _COMPARISON + ")", re.I)
    candidates = set()
    for proof in owner.evidence:
        if (not isinstance(proof, Reference) or proof.start < 0
                or proof.end - proof.start != len(proof.text)):
            continue
        for event in pattern.finditer(proof.text):
            agrees = _agrees(event, change)
            if agrees is None:
                continue
            if not agrees:
                return None
            lo, hi = event.span("event")
            candidates.add(Reference(proof.page, proof.start + lo, proof.start + hi,
                                     proof.text[lo:hi], proof.quote_index))
    return next(iter(candidates)) if len(candidates) == 1 else None
