"""Verify a reader's noun phrase against a literal subject and one complete measured path."""
from decimal import Decimal
import re

from adaptive_document_agent.services.claim_facts import ComparisonSubject, Reference
from adaptive_document_agent.services.relation_spans import keys, occurrences, original

from .exhibit_adjoining import _predicate
from .exhibit_causality import _direction_kind, _statements, require_fact_start
from .exhibit_continuation import COUNTERWEIGHTS, _adjacent
from .exhibit_comparison_cells import comparison_cells
from .exhibit_periods import mentions
from .exhibit_single import _LINK


def literal_reader_noun(proof: Reference, event: Reference, marker: Reference,
                        reader: str, explicit: str) -> Reference:
    """Keep the determiner in the evidence. Only the complete remaining noun is usable in copy."""
    noun = keys(reader)
    full = keys(explicit)
    if (not noun or full[:1] not in {("our",), ("the",)} or full[1:] != noun
            or noun[0] in {"our", "the", "their", "its", "your", "my", "a", "an"}
            or not any(c.isalpha() for c in reader)):
        raise ValueError("The named subject must own the source or displayed series")
    require_fact_start(proof, event)
    subject, verb = _predicate(event, noun)
    hit, = list(occurrences(event.text, noun))
    name = original(event, hit)
    if (verb != marker or keys(subject.text) != full or name.end != subject.end
            or not event.text[name.end-event.start:marker.start-event.start].isspace()
            or re.search(r"\n\s*\n", event.text)):
        raise ValueError("A reader noun must name the complete subject of the dated predicate")
    return name


def _attribution(causal, proof):
    """Account for every word from the comparison through its own direct explanation."""
    event, link = causal.event, causal.link
    statements = _statements(proof)
    sentence = next((s for s in statements if s.start <= event.start < s.end), None)
    if (not sentence or causal.excerpt.start > sentence.start or causal.excerpt.end < sentence.end
            or not event.end <= link.start < link.end < sentence.end
            or proof.text[event.end-proof.start:link.start-proof.start].strip() not in {"", ","}
            or not _LINK.fullmatch(" ".join(link.text.split()))
            or COUNTERWEIGHTS.intersection(keys(sentence.text))):
        raise ValueError("The named comparison requires a complete directly attributed statement")
    following = next(statements, None)
    if (following and _adjacent(proof, sentence, following)
            and COUNTERWEIGHTS.intersection(keys(following.text))):
        raise ValueError("An adjoining offset cannot be omitted from the named comparison")
    cursor = link.end
    for i, branch in enumerate(sorted(causal.graph.branches, key=lambda b: b.reason.start)):
        reason = branch.reason
        gap = proof.text[cursor-proof.start:reason.start-proof.start]
        if (branch.parent or branch.role != "contributes" or branch.link != link
                or not cursor < reason.start < reason.end <= sentence.end
                or (not i and not gap.isspace())
                or (i and keys(gap) not in {(",",), ("and",), (",", "and"), (",", "as", "well", "as")})):
            raise ValueError("Every parallel reason must retain its original attribution")
        cursor = reason.end
    if not sentence.text.endswith((".", "。")) or proof.text[cursor-proof.start:sentence.end-proof.start] not in {
            "", ".", "。"}:
        raise ValueError("The named comparison has an incomplete explanation")


def _rates(causal, levels, magnitude):
    """Check a stated percentage against its own pair, including repeated predicates."""
    event, marker = causal.event, causal.marker
    cursor = marker.end
    for i, level in enumerate(levels):
        amount, date = level.source_amount, level.source_period
        if not amount or not cursor <= amount.start < amount.end < date.start:
            raise ValueError("Each monetary amount needs its own closing date")
        gap = " ".join(event.text[cursor-event.start:amount.start-event.start].casefold().split())
        if i > 1:
            repeated = re.fullmatch(
                r",? ?(?:and )?(?:further )?(increased|decreased|rose|fell|grew|declined) (.+)", gap)
            if not repeated or _direction_kind(repeated[1]) != _direction_kind(marker.text.casefold()):
                raise ValueError("A later level must repeat the same directed predicate")
            gap = repeated[2]
        match = re.fullmatch(r"(?:by (\d+(?:\.\d+)?)\s*% )?(from|to)", gap)
        if (not match or match[2] != ("to" if i else "from") or (i == 1 and match[1])
                or keys(event.text[amount.end-event.start:date.start-event.start]) not in {("for",), ("for", "the")}):
            raise ValueError("A level cannot switch subjects or introduce an unverified qualifier")
        if match[1]:
            pair = levels[:2] if not i else levels[i-1:i+1]
            a, b = (Decimal(str(point.value)) for point in pair)
            if magnitude:
                a, b = abs(a), abs(b)
            rate = Decimal(match[1])
            tolerance = Decimal(5).scaleb(rate.as_tuple().exponent - 1)
            if a <= 0 or rate <= 0 or abs(abs(b-a)*100 - rate*a) > tolerance*a:
                raise ValueError("Reported percentage disagrees with the corresponding monetary cells")
        cursor = date.end
    if event.text[cursor-event.start:].strip() not in {"", ","}:
        raise ValueError("Unverified text after the last dated level")


def verify_reader_series(causal, proof, levels, coordinates, observations, pages, magnitude) -> ComparisonSubject:
    """An exact noun is necessary but insufficient. Prove the displayed alias at every level."""
    _attribution(causal, proof)
    dates = mentions(causal.event)
    rows = [observations[level.observation] for level in levels]
    if (len(rows) < 2 or len(rows) != len(dates) or causal.subject.start != causal.event.start
            or causal.subject.end != causal.reader_noun.end
            or magnitude and any(row.value is None or row.value >= 0 for row in rows)):
        raise ValueError("The reader noun must belong to the complete measured path")
    if any(not date.closing or date.source != level.source_period or level.source_name != causal.subject
           for level, date in zip(levels, dates, strict=True)):
        raise ValueError("Each level must retain the original name and calendar evidence")
    _rates(causal, levels, magnitude)
    return comparison_cells(causal, rows, dates, coordinates, observations, pages)
