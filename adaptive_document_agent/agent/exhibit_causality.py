"""Bind a reported cause to physical evidence without relying on authored text cuts."""
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from adaptive_document_agent.services.calendar_claims import _DATED_PERIOD, _MONTH_YEAR
from adaptive_document_agent.services.claim_facts import CausalGraph, CausalStep, ContinuedReference, Reference
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words
from adaptive_document_agent.services.subject_references import _names

from .change_evidence import _cut, direction_of
from .change_series import _periods
from .exhibit_schema import choose_last
from .chart_operating_timing import _CAUSE, _COORDINATE, _terms
from .operating_evidence import _literal, _sentences
from .source_context_periods import _OPENING_WINDOW


class _Claim(StrictStructuredOutput):
    display_subject: str = Field(min_length=1, max_length=240)
    direction: Literal["increase", "decrease"]
    passage: str
    anchor: str = Field(min_length=1, max_length=180, description="Distinctive words of the reason in evidence.")
    window: str | None = Field(description=(
        "Normally null, including dated comparisons. Only for a component delta lacking its own "
        "dates, quote the complete earlier parent comparison verbatim. Never put a scope ID here."
    ))


class QuotedMovement(_Claim):
    """One source excerpt. Labels point into the original, never into rewritten prose."""
    evidence: str = Field(min_length=1, max_length=3600)
    source_subject: str = Field(min_length=1, max_length=240)


class BranchDeclaration(StrictStructuredOutput):
    node: int = Field(ge=1)
    parent: int = Field(ge=0)
    role: Literal["contributes", "offsets"]
    link: str = Field(min_length=1, max_length=240, description=(
        "Exact attribution words. Never use 'from' alone. Keep a source or starting point "
        "inside its owner's full reason. Quote explicit connectors in full."))
    reason: str = Field(min_length=1, max_length=580)
    direction: Literal["increase", "decrease"] | None
    measure: str | None


class GraphDeclaration(StrictStructuredOutput):
    model_config = choose_last("selected")
    event: str = Field(min_length=1, max_length=3600)
    selected: int = Field(ge=1)
    branches: list[BranchDeclaration] = Field(min_length=1, max_length=32)


class Movement(QuotedMovement):
    """The author supplies the roles. Local checks bind them to this original excerpt."""
    model_config = choose_last("anchor")
    graph: GraphDeclaration
    anchor: str = Field(min_length=1, max_length=180, description=(
        "Copy from the selected branch's reason. For a directed branch use its entire measure. "
        "For a qualitative branch use distinctive words within that reason. The event is a separate span."
    ))


class ArchivedMovement(_Claim):
    """A lossless reader for earlier responses. These fields are never advertised to new writers."""
    effect: str = Field(min_length=1, max_length=1800)
    connector: str = Field(min_length=1, max_length=100)
    cause: str = Field(min_length=1, max_length=1800)


@dataclass(frozen=True)
class CausalEvidence:
    excerpt: Reference | ContinuedReference
    event: Reference
    link: Reference
    reason: Reference | ContinuedReference
    anchor: Reference | ContinuedReference
    marker: Reference
    subject: Reference
    explicit_subject: str | None
    graph: CausalGraph
    steps: tuple[CausalStep, ...] = ()
    passages: tuple[str, ...] = ()
    reader_noun: Reference | None = None

    @property
    def via(self):
        return tuple(step.reason for step in self.steps[:-1])

    def anchor_parts(self):
        if isinstance(self.anchor, ContinuedReference):
            text = self.anchor.text
            return tuple(self.anchor.portion(part.start, part.end)
                         for part in qualitative_parts(Reference(0, 0, len(text), text)))
        return qualitative_parts(self.anchor)


def qualitative_parts(ref: Reference) -> tuple[Reference, ...]:
    """Keep the source intact. Bind its qualitative pieces to their literal offsets."""
    text = ref.text
    masks = [m.span() for pattern in (_MONEY_QUANTITY, _DATED_PERIOD, _MONTH_YEAR, _OPENING_WINDOW, _COORDINATE)
             for m in pattern.finditer(text)]
    # Relative calendar windows qualify a cause, but are not its reporting
    # period. Keep the whole window in the retained graph, outside the
    # qualitative copy slot. Do not drop thresholds or counts of products.
    sequence = words(text)
    for i, word in enumerate(sequence[:-1]):
        if (i < 2 or not word.value.isdecimal() or sequence[i-1].value not in
                {"past", "last", "preceding", "previous", "following"}
                or sequence[i+1].value.rstrip("s") not in {"day", "week", "month", "quarter", "year"}):
            continue
        start = i-2
        if sequence[start].value == "the" and start:
            start -= 1
        if sequence[start].value in {"in", "over", "during", "for", "within"}:
            masks.append((sequence[start].start, sequence[i+1].end))
    if not masks:
        return (ref,)
    spans = []
    cursor = 0
    for start, end in sorted(masks) + [(len(text), len(text))]:
        if cursor < start:
            terms = words(text[cursor:start])
            while terms and terms[-1].value in {",", "in", "during", "on", "of", "for", "by", "at"}:
                terms.pop()
            if terms and any(w.value.isalpha() for w in terms):
                spans.append(_cut(ref, cursor + terms[0].start, cursor + terms[-1].end))
        cursor = max(cursor, end)
    if not any(_terms(part.text.casefold()) for part in spans):
        raise ValueError("The dated or quantified reason has no qualitative anchor")
    return tuple(spans)


def locate(ref, text):
    span = _literal(ref.text, text)
    if not span:
        raise ValueError("Expected a unique literal source role in its own passage")
    return original(ref, span)


def _excerpt(proof, plan):
    if isinstance(plan, QuotedMovement):
        return locate(proof, plan.evidence)
    # Earlier clients either retained separators or stripped them independently.
    # Resolve a single contiguous original span, never three independent matches.
    fields = (plan.effect, plan.connector, plan.cause)
    spans = {span for candidate in ("".join(fields), " ".join(fields))
             if (span := _literal(proof.text, candidate))}
    if len(spans) != 1:
        raise ValueError("Expected one contiguous source excerpt for the reported cause")
    return original(proof, spans.pop())


def _link_positions(prefix):
    """Locate the same attribution links in both original and visible language."""
    tokens = words(prefix)
    # Use physical token positions, including when a PDF broke a phrase across lines.
    normalized = " ".join(w.value for w in tokens)
    positions = {}
    pos = 0
    for index, word in enumerate(tokens):
        positions[pos] = index
        pos += len(word.value) + 1
    spans = set()
    for match in _CAUSE.finditer(normalized):
        if match.start() in positions:
            start = positions[match.start()]
            spans.add((start, start + len(match[0].split()) - 1))
    for i, word in enumerate(tokens):
        if word.value == "because" and not any(first == i for first, _ in spans):
            spans.add((i, i))
        if (i and word.value == "from" and tokens[i-1].value in
                {"arose", "arising", "stemmed", "stemming", "resulted", "resulting"}):
            spans.add((i-1, i))
    for first, last in sorted(spans):
        if first and tokens[first-1].value in {"primarily", "mainly", "largely", "principally"}:
            first -= 1
        yield tokens[first].start, tokens[last].end


RECOVERY_VERBS = frozenset({"rebounded", "recovered"})


def require_fact_start(proof, event):
    """The selected clause cannot discard a condition or forecast before its subject."""
    for statement in _statements(proof):
        if statement.start <= event.start < statement.end:
            prefix = keys(statement.text[:event.start-statement.start])
            if prefix in {(), ("however", ","), ("nevertheless", ","), ("meanwhile", ",")}:
                return
    raise ValueError("The selected movement omits a source qualification")


def _direction_kind(token):
    verbs = {"increased": "increase", "decreased": "decrease", "rose": "increase", "fell": "decrease",
             "grew": "increase", "declined": "decrease"}
    return verbs.get(token) or direction_of(token)


def _direction(event, direction, *, single=False):
    # An accompanying participle can contradict a finite predicate. It
    # cannot supply an independent historical movement on its own.
    accompanying = {"rising": "increase", "increasing": "increase", "growing": "increase",
                    "falling": "decrease", "declining": "decrease", "decreasing": "decrease"}
    matches = [(word, "increase" if word.value in RECOVERY_VERBS else _direction_kind(word.value))
               for word in words(event.text)]
    if any(accompanying.get(word.value, direction) != direction for word, _ in matches):
        raise ValueError("Conflicting source direction in the reported change")
    if single:
        # Comparatives can qualify a named level at a single date. They
        # cannot establish a baseline or a comparison interval.
        degree = {"higher": "increase", "lower": "decrease"}
        matches = [(word, kind or degree.get(word.value)) for word, kind in matches]
    found = [word for word, kind in matches if kind]
    if len(found) > 1 and any(word.value in RECOVERY_VERBS for word in found):
        raise ValueError("A reported recovery must be the sole movement of its dated interval")
    if not found or any(kind and kind != direction for _, kind in matches):
        raise ValueError("Missing or conflicting source direction")
    return _cut(event, found[0].start, found[0].end)


def _resumes(statement, subject, direction, *, named):
    """Check what the follow-up attributes, independently of verb position and voice."""
    label = keys(subject)
    hits = list(_names(statement, label))
    if len(hits) > 1 or (named and not hits):
        raise ValueError("The attribution does not resume the displayed series")
    if hits:
        hit, = hits
        statement = statement[:hit.start] + " " + statement[hit.end:]
    if named:
        # A named event is checked independently against the full series.
        # Calendar words are period operands, not additional subject names.
        # An unbound continuation (named=False) gets no such permission.
        for calendar in reversed(list(_DATED_PERIOD.finditer(statement))):
            statement = statement[:calendar.start()] + " " + statement[calendar.end():]
    terms = keys(statement)
    if not any(direction_of(token) == direction for token in terms):
        raise ValueError("The explanation must refer to the same directed change")
    rest = " ".join(token for token in terms if not direction_of(token) and not token.endswith("ly"))
    if _terms(rest) - {"is", "are", "these", "those"}:
        raise ValueError("The attribution introduces a different subject")


def _continuity(event, subject, marker):
    """An intervening independent clause cannot inherit an earlier subject."""
    if marker.start < subject.end:
        return
    gap = event.text[max(0, subject.end-event.start):marker.start-event.start]
    tokens = keys(gap)
    for i, token in enumerate(tokens):
        if token in {"and", "but", "whereas", "while", "or", ";"}:
            rest = " ".join(t for t in tokens[i+1:] if not t.endswith("ly"))
            if _terms(rest) - {"further"}:
                raise ValueError("A separate clause intervenes before the source movement")


def _subject(proof, event, marker, subject, display, explicit, *, allow_alias):
    """Use the actual source name or a same-sentence antecedent. Never invent an omitted label."""
    target = keys(explicit or subject)
    if not target:
        raise ValueError("Missing source subject")
    local = list(_names(event.text, target))
    if keys(marker.text) in {("higher",), ("lower",)}:
        prefix = keys(event.text[:marker.start-event.start])
        if set(prefix) - {"the", "our", "their", "its", "a", "an", "relatively"}:
            raise ValueError("Ambiguous subject of a qualified level")
        hits = [s for s in occurrences(event.text, target)
                if event.start+s.start >= marker.end and not event.text[marker.end-event.start:s.start].strip()]
        if len(hits) != 1:
            raise ValueError("A comparative modifier must identify the complete measured subject")
        return original(event, hits[0])
    if not local and target[0] in {"our", "its", "their", "the"}:
        # A quoted determiner can itself introduce the subject after a comma.
        # Retain the whole literal phrase, without dropping any modifiers.
        local = [hit for hit in occurrences(event.text, target)
                 if event.text[:hit.start].rstrip().endswith((",", "，"))]
    if local:
        ref = original(event, local[0])
        if (ref.start == event.start and not proof.text[:event.start-proof.start].rstrip().endswith((",", "，"))
                and not any(
                    proof.start + hit.start == ref.start for hit in _names(proof.text, target))):
            raise ValueError("The source effect begins inside another subject")
        return ref
    if not allow_alias:
        raise ValueError("A literal source subject is required")
    # Ellipsis is confined to the current sentence. For an archived plan, an
    # alternate display name can only identify a series with verified levels.
    before = proof.text[:event.start-proof.start]
    parts = list(_sentences(before))
    context = parts[-1] if parts and not parts[-1].text.endswith((".", ";", "!", "?", "。", "；")) else None
    if context:
        for label in dict.fromkeys([target] if explicit else [target, keys(display)]):
            hits = list(_names(context.text, label))
            if len(hits) == 1 and (label == target or list(_names(proof.text, target))):
                return original(original(proof, context), hits[0])
    if explicit or keys(subject) != keys(display):
        raise ValueError("The cited comparison has no compatible source subject")
    # Old plans sometimes supplied only the table label. Preserve the literal
    # subject context of the signed predicate. Its identity still requires a
    # unique join on every dated amount, including any intervening levels.
    prefix = words(event.text[:marker.start-event.start])
    start = max((i+1 for i, w in enumerate(prefix) if w.value in {",", ":", ";", "."}), default=0)
    label = prefix[start:]
    if not label or not _terms(" ".join(w.value for w in label)) & _terms(display.casefold()):
        raise ValueError("Missing literal subject context for displayed alias")
    return _cut(event, label[0].start, label[-1].end)


def _statements(excerpt):
    """Keep enumerated causes together. A later sentence owns its own evidence."""
    start = None
    for span in _sentences(excerpt.text):
        if start is None:
            start = span.start
        if not span.text.endswith((";", "；")) or span.end == len(excerpt.text):
            yield _cut(excerpt, start, span.end)
            start = None


def _intermediate(statement, parent, child):
    """An embedded movement may itself have a cause. A new assertion cannot supply it."""
    region = _cut(statement, parent.end-statement.start, child.start-statement.start)
    tokens = words(region.text)
    if (not tokens or not _terms(region.text.casefold()) or _COORDINATE.search(region.text)
            or set(keys(region.text)) & {";", "；", "but", "while", "whereas"}):
        raise ValueError("A distinct event cannot be used as an intermediate reason")
    phrase = _cut(region, tokens[0].start, tokens[-1].end)
    markers = [t for t in tokens if _direction_kind(t.value)]
    if not markers:
        return CausalStep(parent, phrase)
    if len(markers) != 1 or not direction_of(markers[0].value):
        raise ValueError("An intermediate change must identify one dependent measure")
    marker, = markers
    tail = [t for t in tokens if t.start >= marker.end]
    if not tail or tail[0].value not in {"in", "of"}:
        raise ValueError("Missing the measure of the intermediate change")
    tail = tail[1:]
    while tail and tail[-1].value in {",", "，"}:
        tail.pop()
    if not tail:
        raise ValueError("Missing the measure of the intermediate change")
    measure = _cut(region, tail[0].start, tail[-1].end)
    if not _terms(measure.text.casefold()) - {"it", "them", "these", "those", "such", "they"}:
        raise ValueError("An intermediate change cannot use an unresolved reference")
    return CausalStep(parent, phrase, direction_of(marker.value), measure)


def check_visible_link(text, step):
    """Each pair of visible reasons must still be connected in the supported direction."""
    links = list(_link_positions(text))
    if len(links) != 1:
        raise ValueError("Missing or ambiguous intermediate causal link")
    (start, end), = links
    outside = keys(text[:start]) + keys(text[end:])
    emphasis = {"primarily", "mainly", "largely", "principally"}
    if (set(outside) - {",", "，", "a", "an", "the"}
            or emphasis.intersection(keys(text[start:end])) and not emphasis.intersection(keys(step.link.text))):
        raise ValueError("Changed intermediate causal relationship")


def _event_parts(excerpt, anchor, plan, scope, statement, previous, link):
    before = statement.text[:link.start-statement.start].rstrip()
    after = statement.text[link.end-statement.start:].lstrip()
    event = _cut(statement, 0, len(before))
    reason = _cut(statement, len(statement.text)-len(after), len(statement.text))
    if not before:
        # A leading reason can precede the affected measure. No punctuation
        # positions or model-provided source offsets are needed.
        if not isinstance(plan, QuotedMovement):
            raise ValueError("A leading reason requires an explicit source name")
        name = locate(reason, plan.source_subject)
        if name.start < anchor.end:
            raise ValueError("The cause cannot supply its own effect")
        event = _cut(reason, name.start-reason.start, len(reason.text))
        reason = _cut(reason, 0, name.start-reason.start)
    elif not plan.window and previous and not _COORDINATE.search(event.text):
        event = _cut(excerpt, previous.start-excerpt.start, event.end-excerpt.start)
    periods = list(_periods(event))
    # A coordinated statement can report multiple independent series. Do
    # not trim a same-basis sequence to force an unsupported subinterval.
    labels = scope.split(" to ")
    if periods and periods[0].label != labels[0]:
        starts = [i for i, p in enumerate(periods) if p.label == labels[0]]
        if len(starts) == 1 and periods[starts[0]-1].duration != periods[starts[0]].duration:
            start = periods[starts[0]-1].source.end - event.start
            event = _cut(event, start, len(event.text))
    verified_clause = event.text + " " + statement.text[:max(anchor.end, event.end)-statement.start]
    if set(keys(verified_clause)) & {
            "not", "never", "neither", "without", "no"}:
        raise ValueError("Missing affirmative evidence for this cause")
    return event, reason


def resolve_cause(proof, plan, subject, scope, *, allow_alias, excerpt=None, explicit=None, activity=None,
                  table_event=None):
    """Bind an anchored reason to one reported change, preserving all original page offsets."""
    if excerpt is None:
        excerpt = _excerpt(proof, plan)
        explicit = getattr(plan, "source_subject", None)
    elif locate(proof, excerpt.text) != excerpt:
        raise ValueError("Stale source attribution excerpt")
    from .exhibit_graph import resolve_declared_graph, validate_graph
    continued = None
    if isinstance(plan, Movement):
        event, link, reason, graph, anchor, continued = resolve_declared_graph(
            excerpt, plan, proof=proof, event=table_event,
            comparison=allow_alias and not activity and " to " in scope)
    else:
        from .exhibit_legacy_graph import resolve_legacy_graph
        # Intersect the archived activity and the excerpt before locating a repeated anchor.
        region = locate(excerpt, activity.source_activity) if activity else excerpt
        anchor = locate(region, plan.anchor)
        event, link, reason, graph = resolve_legacy_graph(excerpt, anchor, plan, scope)
    if not _terms(anchor.text.casefold()) or not any(ch.isalpha() for ch in anchor.text):
        raise ValueError("A reason needs a distinctive source anchor")
    if continued and (" to " not in scope or not link.start <= continued.start < continued.end <= link.end):
        raise ValueError("A continued series needs its own attribution and comparison")
    marker = continued or _direction(event, plan.direction, single=" to " not in scope)
    if marker.text.casefold() in RECOVERY_VERBS:
        if " to " not in scope or plan.window or not isinstance(plan, Movement) or continued:
            raise ValueError("A recovery needs an explicitly named, dated comparison")
        require_fact_start(proof, event)
        if keys(event.text[:marker.start-event.start]) != keys(plan.source_subject):
            raise ValueError("Copy the complete source subject from this recovery event before its direction")
    reader_noun = None
    if explicit and keys(subject) not in (keys(explicit), keys(plan.display_subject)):
        if (not allow_alias or not isinstance(plan, Movement) or plan.window or activity or continued
                or " to " not in scope or explicit != plan.source_subject):
            raise ValueError("The named subject must own the source or displayed series")
        from .exhibit_comparison_subject import literal_reader_noun
        reader_noun = literal_reader_noun(proof, event, marker, subject, explicit)
        validate_graph(graph, excerpt, anchor, reader_noun)
    name = _subject(proof, event, marker, subject, plan.display_subject, explicit, allow_alias=allow_alias)
    if (allow_alias and isinstance(plan, Movement) and explicit and keys(explicit) == keys(subject)
            and keys(subject) != keys(plan.display_subject)
            and event.start <= name.start < name.end <= marker.start < event.end
            and keys(event.text[:name.start-event.start])[-1:] in {("our",), ("the",), ("their",), ("its",)}):
        raise ValueError("Keep the original determiner in the explicit comparison subject")
    parts = list(_sentences(event.text))
    if len(parts) == 2:
        resumed = original(event, parts[1])
        _resumes(resumed.text, name.text, plan.direction, named=marker.start >= resumed.start)
    if not continued and not plan.window and (len(parts) == 1 or marker.start < event.start + parts[0].end):
        _continuity(event, name, marker)
    validate_graph(graph, excerpt, anchor, name)
    steps = tuple(CausalStep(b.link, anchor if b.node == graph.selected else b.reason, b.direction, b.measure)
                  for b in graph.path(graph.selected))
    evidence = CausalEvidence(excerpt, event, link, reason, anchor, marker, name, explicit, graph, steps,
                              reader_noun=reader_noun)
    evidence.anchor_parts()
    return evidence
