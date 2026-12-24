"""Retain source-only calendar annotations separately from measured operands."""
import re

from adaptive_document_agent.models.summary import SummaryValueLink
from adaptive_document_agent.services.number_words import cardinal_claim_text
from adaptive_document_agent.services.summary_ranges import locate_range


def _layout(text):
    # These two kinds of line wrap do not insert a lexical separator. Never
    # remove a space between digits, or join ordinary neighbouring words.
    text = re.sub(r"(?<=[a-zA-Z]-)[ \t]*\r?\n\s*(?=[a-zA-Z])", "", text)
    text = re.sub(r"(?<=[\u3400-\u9fff])[ \t]*\r?\n\s*(?=[\u3400-\u9fff])", "", text)
    return " ".join(text.split())


def _time_phrase(link, before, after):
    displayed = " ".join(link.value_text.split())
    if re.fullmatch(r"(?:19|20)\d{2}", displayed):
        return (link.period_text in ("", displayed)
                and re.search(r"(?i)\b(?:in|since|during|by|from)\s+$", before)
                and re.match(r"\s*(?:$|[.,;:)](?!\d))", after))
    if not link.period_text or link.role != "forecast":
        return False
    period = " ".join(link.period_text.split())
    if not re.fullmatch(r"(?i)(?:in|over|during|within|for) the next " + re.escape(displayed), period):
        return False
    if not " ".join((before + displayed).split()).endswith(period):
        return False
    return re.fullmatch(r"(?i)\d+(?: (?:to|or) \d+)? (?:days?|weeks?|months?|years?)",
                        cardinal_claim_text(displayed))


def calendar_annotations(fact, quote):
    """Validate a temporal-only set of surplus tags on a verbatim passage.

    The original passage can be kept for later editorial interpretation. It
    supplies no measured fact. Preserve the submitted tags in the reading
    audit. Mixed or changed claims still need the normal measurement proof.
    """
    if (not fact.evidence or not fact.value_links or _layout(fact.text) != _layout(quote)
            or any(isinstance(link, SummaryValueLink) for link in fact.value_links)):
        return None
    from adaptive_document_agent.services.executive_brief import _quantities
    from adaptive_document_agent.services.summary_value_spans import occurrences
    if any(occurrences(fact.text)) or any(occurrences(quote)):
        return None
    end = 0
    annotations = []
    remainder = []
    for link in fact.value_links:
        try:
            span = locate_range(quote, link.value_text)
        except ValueError:
            return None
        left = quote[:span.start]
        if (span.start < end or link.subject != link.source_subject
                or not _time_phrase(link, left, quote[span.end:])):
            return None
        sentence = re.split(r"(?<=[.!?。！？;；])\s+", left)[-1]
        name = " ".join(link.source_subject.split())
        if (not any(c.isalpha() for c in name) or len(re.findall(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)", " ".join(sentence.split()))) != 1):
            return None
        annotations.append(dict(declaration=link.model_dump(), span=span.model_dump()))
        remainder.append(quote[end:span.start])
        end = span.end
    remainder.append(quote[end:])
    if _quantities(" ".join(remainder)):
        return None
    return annotations
