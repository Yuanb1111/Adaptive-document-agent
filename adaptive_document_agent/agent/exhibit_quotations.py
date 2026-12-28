"""Offer intact source sentences as an alternative to paraphrasing an explanation."""
import re
from typing import Annotated, Literal

from pydantic import Field, create_model

from adaptive_document_agent.services.claim_facts import Reference
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed

from .exhibit_causality import _statements
from .review_source_notes import original_sentence


class Quotation(Closed, frozen=True):
    """Both the writer's ID and the unmodified physical span survive publication."""
    sentence_id: str
    passage: str
    page: int
    start: int
    end: int
    text: str

    def note(self) -> dict:
        return dict(page=self.page, sentence=self.text)


class SentenceSelection(Closed):
    sentence_ids: list[str] = Field(min_length=1, max_length=2)


def selection_schema(choices):
    # Oversized native enums cannot represent the whole menu. Keep every
    # option in the message and check membership locally on either route.
    key = (Literal[tuple(choices)] if len(choices) <= 800 and sum(map(len, choices)) <= 15000
           else Annotated[str, Field(pattern=r"^p[0-9]+\.[0-9]+/[0-9]+$")])
    return create_model("QuotedEvidence", __base__=SentenceSelection, sentence_ids=(
        list[key], Field(min_length=1, max_length=2, description=(
            "One or two distinct, self-contained source excerpts to publish verbatim. "
            "Copy their exact keys from display_sentences. Do not supply text or infer causality."
        ))))


# A sentence resumed by a counterweight or explanation cannot stand alone.
# This only controls what may be copied verbatim. It assigns no causal roles.
_DEPENDENT = re.compile(
    r"^(?:this|these|that|those|they|it|such|which|however|nevertheless|whereas|"
    r"but|and|in contrast|by contrast|on the other hand|the (?:change|increase|decrease) (?:was|is))\b",
    re.I,
)


def dated_explanation(page_text, text):
    """Quote an entire paragraph of dated changes with their dependent explanations.

    The source itself owns all attribution. Never extract a reason on its own,
    split a progression at 'further', or paraphrase an incidental clause as a cause.
    """
    raw = ' '.join(text.split())
    if (not 12 <= len(raw) <= 580 or not raw[0].isupper() or _DEPENDENT.match(raw)
            or not re.search(r'\. (?:The|This) (?:increase|decrease) ', raw)
            or re.search(r'\.{3,}|\t|\n\s*\n', text)):
        return None
    paragraphs = [' '.join(s.split()) for s in re.split(r'\n\s*\n', page_text)]
    if paragraphs.count(raw) != 1 or ' '.join(page_text.split()).count(raw) != 1:
        return None
    index = paragraphs.index(raw)
    if index+1 < len(paragraphs) and _DEPENDENT.match(paragraphs[index+1]):
        return None
    parts = [s.text for s in _statements(Reference(0, 0, len(raw), raw))]
    if len(parts) not in (2, 4) or ' '.join(parts) != raw:
        return None
    topic = None
    for event, follow in zip(parts[::2], parts[1::2], strict=True):
        change = re.fullmatch(r'(?P<name>[^.,;:!?]{2,140}?) (?P<again>further )?'
                              r'(?P<verb>increased|rose|grew|decreased|declined|fell) '
                              r'(?:from|to) .*\b(?:19|20)\d{2}\.', event)
        if not change or change['again'] and topic is None:
            return None
        if topic is not None and change['name'] != topic:
            return None
        topic = change['name']
        direction = 'increase' if change['verb'] in {'increased', 'rose', 'grew'} else 'decrease'
        if not re.fullmatch(r'(?:The|This) ' + direction + r' (?:was|is) '
                            r'(?:(?:mainly|primarily|largely|principally) )?'
                            r'(?:due to|attributable to|driven by|explained by) .+\.', follow):
            return None
    return raw


def sentence_menu(source, passages):
    """Index complete, unique sentences inside the actual supplied paragraphs."""
    options = {}
    for key, text in passages.items():
        if key not in source or text != source[key].text:
            raise ValueError("A quotation must come from an unchanged supplied passage")
        page, start, stop = source.spans[key]
        original = source.pages[page]
        if (source[key].page != page or not 0 <= start < stop <= len(original)
                or original[start:stop] != text):
            raise ValueError("Stale source coordinates for an exhibit quotation")
        paragraph = Reference(page, start, stop, text)
        if dated_explanation(original, text):
            identifier = f"{key}/1"
            options[identifier] = Quotation(sentence_id=identifier, passage=key, page=page,
                                              start=start, end=stop, text=text)
            continue
        for number, sentence in enumerate(_statements(paragraph), 1):
            raw = sentence.text
            if (not 12 <= len(raw) <= 580 or not raw[0].isupper()
                    or not raw.endswith((".", "!", "?")) or _DEPENDENT.match(raw)
                    or len(re.findall(r"[^\W\d_]+", raw)) < 4
                    or re.search(r"\.{3,}|\t|\n\s*\n", raw)):
                continue
            tail = original[sentence.end:]
            if _DEPENDENT.match(tail.lstrip()) and not re.match(r"^\s*\n\s*\n", tail):
                continue
            try:
                original_sentence(original, raw)
            except ValueError:
                continue
            identifier = f"{key}/{number}"
            options[identifier] = Quotation(sentence_id=identifier, passage=key, page=page,
                                              start=sentence.start, end=sentence.end, text=raw)
    return options


def checked_quotations(choices, plan, source, pages):
    """Rebuild the identifier, original offsets and exact text before using any quotation."""
    if not choices:
        return
    if plan.drivers or len(choices) > 2 or len({" ".join(q.text.split()) for q in choices}) != len(choices):
        raise ValueError("Quoted evidence must be distinct and separate from paraphrased drivers")
    offered = {}
    for q in choices:
        if q.passage not in source or q.page not in source.pages:
            raise ValueError("Detached exhibit quotation")
        offered[q.passage] = source[q.passage].text
        if pages and [p.text for p in pages if p.page_number == q.page] != [source.pages[q.page]]:
            raise ValueError("Changed physical page for an exhibit quotation")
    available = sentence_menu(source, offered)
    if any(available.get(q.sentence_id) != q for q in choices):
        raise ValueError("Changed or incomplete source sentence on an exhibit")
    source.citations([*plan.citations(), *offered])


def authored_notes(record, owner):
    """Retain physical span indices when a rewrite repeats an independent disclosure."""
    saved = (record.get("fact_bindings") or {}).get(owner, {})
    auth = saved.get("authorship") or {}
    reviewed = {(n["page"], " ".join(n["sentence"].split()))
                for n in record.get("review_source_notes", {}).get(owner, ())
                if not n.get("cells") and not n.get("replaces")}
    quotes = [Quotation.model_validate(q) for q in auth.get("quotations", ())]
    return {i: q.note() for i, q in enumerate(quotes)
            if (q.page, " ".join(q.text.split())) not in reviewed}


def publication_notes(record, owner):
    """Print a shared literal once, retaining the independently reviewed disclosure."""
    return [*authored_notes(record, owner).values(), *record.get("review_source_notes", {}).get(owner, ())]


def revision_notes(previous, proposed, owner):
    """Bind each writer's own quotations and carry the independent review edits unchanged."""
    before = previous.get("review_source_notes", {}).get(owner, [])
    after = proposed.get("review_source_notes", {}).get(owner, [])
    if before != after:
        raise ValueError("A writer revision cannot change independently reviewed source notes.")
    return publication_notes(previous, owner), publication_notes(proposed, owner)
