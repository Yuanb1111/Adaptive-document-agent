"""A subject belongs to a statement. The exact words identifying it are written once."""
from dataclasses import replace
from typing import Literal
from unicodedata import category

from pydantic import BaseModel, ConfigDict, Field

from adaptive_document_agent.services.claim_facts import Fact, Mention, tokens
from adaptive_document_agent.services.subject_references import bind_reference, named_continuation, opening_reference


Link = Literal["name", "paraphrase", "reference", "aspect"]


def splits_word(text: str, pos: int) -> bool:
    """A cut inside a cased word or number, without assuming Chinese word separators."""
    return 0 < pos < len(text) and all(category(c) in {"Ll", "Lt", "Lu", "Nd"}
                                       for c in text[pos-1:pos+1])


def original_span(text: str, fragment: str) -> tuple[int, int]:
    """Locate a unique case-equivalent span. Offsets always address the untouched copy."""
    key = fragment.strip().casefold()
    if not key:
        raise ValueError("Missing visible expression")
    # A source character can have multiple code points after case folding.
    # Disallow a match through the middle of such a character.
    offsets = {0: 0}
    pos = 0
    for index, char in enumerate(text, 1):
        pos += len(char.casefold())
        offsets[pos] = index
    folded = text.casefold()
    first = folded.find(key)
    last = first + len(key)
    if first not in offsets or last not in offsets or first != folded.rfind(key):
        raise ValueError(f"Expected a unique expression {fragment!r} in its own field")
    return offsets[first], offsets[last]


class ReferenceLink(BaseModel):
    """Explicit link to an earlier name. All positions are resolved against original text."""
    model_config = ConfigDict(extra="forbid", strict=True)

    kind: Literal["reference"]
    antecedent: Literal["judgment", "qualification"]
    antecedent_passage: str = Field(min_length=1)
    passage: str = Field(min_length=1)
    source_form: str = Field(min_length=1, max_length=240)
    predicate: str = Field(min_length=1, max_length=300)


class ChangeLink(BaseModel):
    """The visible reference denotes the change over the driver's selected row pair."""
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["change"]
    passage: str = Field(min_length=1)
    direction: Literal["increase", "decrease"]
    source_subject: str = Field(min_length=1, max_length=200)


class FullWording(BaseModel):
    """The text owns the punctuation and spacing. A label can only point into it."""
    model_config = ConfigDict(extra="forbid", strict=True)

    body: str = Field(min_length=1, max_length=870, description="Complete reader text including punctuation.")
    mention: str = Field(min_length=1, max_length=240, description=(
        "Verbatim subject expression. A repeated decision name needs an explicit benchmark predicate."))
    link: Link | ReferenceLink | ChangeLink

    @property
    def text(self):
        return self.body

    def positions(self):
        size = len(self.mention)
        return [i for i in range(len(self.body) - size + 1)
                if self.body.startswith(self.mention, i)
                and not splits_word(self.body, i) and not splits_word(self.body, i + size)]

    def bind(self, subject: str, body: str) -> Mention:
        if isinstance(self.link, (ReferenceLink, ChangeLink)):
            raise ValueError("An explicit subject reference needs its antecedent and original evidence")
        hits = self.positions()
        if self.mention != self.mention.strip() or len(hits) != 1:
            raise ValueError("Expected one exact subject mention in the complete wording")
        start, = hits
        return _bind(subject, self.body, body, start, self.mention, self.link)


def _whole(text, phrase):
    try:
        first, last = original_span(text, phrase)
    except ValueError:
        return False
    return not splits_word(text, first) and not splits_word(text, last)


class Wording(BaseModel):
    """Segmented declarations retained for drafts written before complete prose."""
    model_config = ConfigDict(extra="forbid", strict=True)

    before: str = Field(max_length=870, description="Text up to the mention, including any separating space. May be empty.")
    mention: str = Field(min_length=1, max_length=240, description=(
        "Write the short visible phrase for this subject here, once. No surrounding spaces."))
    after: str = Field(max_length=870, description="Remaining copy with its leading space or punctuation. May be empty.")
    link: Link = Field(description=(
        "How this phrase functions in context: name (full or short), paraphrase, reference "
        "to an unambiguous local antecedent, or aspect (a related component or test)."))

    @property
    def text(self):
        return self.before + self.mention + self.after

    def separated(self, subject: str) -> "Wording":
        """Resolve a missing separator only at an independently attested name.

        Never split the body of a new declaration, a number or a single-letter
        fragment. An unsupported join remains visible to the ordinary cut check.
        """
        if self.link != "name" or not self.mention.strip():
            return self
        start = len(self.before)
        end = start + len(self.mention)
        left, right = (splits_word(self.text, i) for i in (start, end))
        if not (left or right):
            return self
        if not any(_whole(part, self.mention) for part in (subject, self.before, self.after)):
            return self
        label = tokens(self.mention)
        joins = []
        if left:
            joins.append((tokens(self.before)[-1], label[0]))
        if right:
            joins.append((label[-1], tokens(self.after)[0]))
        for a, b in joins:
            if any(not t.value.isalpha() or len(t.value) < 2 for t in (a, b)):
                return self
            if any(_whole(part, a.value + b.value) for part in (subject, self.before, self.after)):
                return self
        return self.model_copy(update=dict(before=self.before + (" " if left else ""),
                                           after=(" " if right else "") + self.after))

    def projected(self) -> "Wording":
        """Handle a detached name after an already complete English sentence.

        Keep the wire fields intact. Reuse an existing mention only if there is
        exactly one whole name. Otherwise display it as a separate topic, never
        guess which pronoun, component or occurrence the writer meant.
        """
        if (self.link != "name" or self.after or not self.before.endswith(".")
                or not self.mention.isascii() or not self.mention[:1].islower()
                or not all(word.isalpha() for word in self.mention.split(" "))):
            return self
        try:
            first, end = original_span(self.before, self.mention)
        except ValueError:
            pass
        else:
            if not splits_word(self.before, first) and not splits_word(self.before, end):
                return Wording(before=self.before[:first], mention=self.before[first:end],
                               after=self.before[end:], link=self.link)
        return Wording(before="", mention=self.mention, after=" — " + self.before, link=self.link)

    def bind(self, subject: str, body: str) -> Mention:
        return _bind(subject, self.text, body, len(self.before), self.mention, self.link)


def _bind(subject: str, original: str, body: str, start: int, mention: str, link: Link) -> Mention:
    """Transfer a verified occurrence without guessing a new position in edited text."""
    if not subject.strip() or subject != subject.strip() or not any(c.isalpha() for c in subject):
        raise ValueError("Expected a meaningful semantic subject")
    phrase = mention.strip()
    if not any(c.isalnum() for c in phrase):
        raise ValueError("Expected a nonblank subject mention")
    # Published drivers may expand a quoted day-count convention. Transfer
    # through an unchanged prefix or suffix only.
    if body != original:
        starts = set()
        if body.startswith(original[:start + len(mention)]):
            starts.add(start)
        if body.endswith(original[start:]):
            starts.add(len(body) - len(original) + start)
        if len(starts) != 1:
            raise ValueError("Changed or ambiguous driver mention")
        start, = starts
    start += len(mention) - len(mention.lstrip())
    end = start + len(phrase)
    if body[start:end] != phrase:
        raise ValueError("Stale subject mention")
    if splits_word(body, start) or splits_word(body, end):
        raise ValueError("Subject mention splits a word or number")
    spelling = ("exact" if subject == phrase else
                "casefold_equal" if subject.casefold() == phrase.casefold() else "different")
    return Mention(start, end, phrase, link, spelling)


def bind_decision(fact, test):
    """Resolve the two operands through the authored predicate, never by first occurrence."""
    wording = test.wording
    if not isinstance(wording, FullWording):
        return bind_wording(fact, wording)
    hits = wording.positions()
    if not hits:
        from .exhibit_question_spans import compound_name
        if visible := compound_name(test, fact):
            return bind_wording(fact, wording.model_copy(update={"mention": visible}))
    if len(hits) != 2:
        return bind_wording(fact, wording)
    from adaptive_document_agent.services.claim_facts import WordingSpan
    from adaptive_document_agent.services.decision_comparisons import bind_comparison
    from .exhibit_predicates import local_term
    if (len(test.arguments) != 1 or not isinstance(wording.link, str)
            or wording.mention != wording.mention.strip()):
        raise ValueError("Repeated subjects require one comparison predicate")
    arg, = test.arguments
    if getattr(arg, "owner", None) != "judgment" or arg.role != "intended_outcome":
        raise ValueError("Missing declared comparison predicate")
    predicate, a, b = local_term(fact.text, arg.predicate, arg.term, linked=True)
    tested, benchmark = (_bind(fact.subject, wording.body, fact.text, start, wording.mention, wording.link)
                         for start in hits)
    return bind_comparison(fact, tested, benchmark, predicate, WordingSpan(a, b, fact.text[a:b]), arg.passage)


def bind_wording(fact: Fact, wording: FullWording | Wording, earlier=()) -> Fact:
    """Keep raw model fields separate from the verified occurrence used downstream."""
    link = wording.link
    if isinstance(link, ChangeLink):
        raise ValueError("A change link belongs to a reported cause with displayed comparison rows")
    explicit = link if isinstance(link, ReferenceLink) else None
    if explicit:
        visible = wording.model_copy(update={"link": "reference"})
    elif (isinstance(wording, FullWording) and earlier and link in {"name", "reference"}
          and wording.mention.casefold() == fact.subject.casefold() and not wording.positions()):
        # A copied label is not a visible mention. Only a grounded continuation
        # of an earlier name can supply it. Never repair ambiguous literal hits.
        phrase = opening_reference(wording.body, fact.subject)
        if not phrase:
            raise ValueError("Missing subject name or verifiable local reference")
        visible = wording.model_copy(update={"mention": phrase, "link": "reference"})
    else:
        located = replace(fact, mention=wording.bind(fact.subject, fact.text))
        if not isinstance(wording, FullWording) or not named_continuation(located, earlier):
            return located
        return bind_reference(replace(located, mention=replace(located.mention, link="reference")), earlier)
    located = replace(fact, mention=visible.bind(fact.subject, fact.text))
    return bind_reference(located, earlier, explicit)
