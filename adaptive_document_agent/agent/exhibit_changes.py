"""Bind an omitted measure to the selected change, never to a nearby cause."""
from dataclasses import replace

from adaptive_document_agent.services.claim_facts import ChangeEvidence, Mention, Role
from adaptive_document_agent.services.relation_spans import keys, words
from adaptive_document_agent.validation.claim_validator import determine_trend_state, TrendState
from .change_evidence import direction_of, reported_changes
from .chart_operating_timing import _CAUSE
from .exhibit_wording import ChangeLink, FullWording

_DEFINITE = {"the", "this", "that"}
_MAGNITUDES = {TrendState.LOSS_NARROWED, TrendState.DEFICIT_NARROWED, TrendState.OUTFLOW_NARROWED,
               TrendState.LOSS_WIDENED, TrendState.DEFICIT_WIDENED, TrendState.OUTFLOW_INCREASED}
_UP = {TrendState.INCREASED, TrendState.LOSS_WIDENED, TrendState.DEFICIT_WIDENED, TrendState.OUTFLOW_INCREASED}
_DOWN = {TrendState.DECREASED, TrendState.LOSS_NARROWED, TrendState.DEFICIT_NARROWED, TrendState.OUTFLOW_NARROWED}


def needs_change(statement):
    wording = statement.wording
    if not isinstance(wording, FullWording):
        return False
    if isinstance(wording.link, ChangeLink):
        return True
    label = keys(wording.mention)
    if statement.relation == "reported_cause":
        relation = _CAUSE.search(wording.body.lower())
        if relation:
            prefix = words(wording.body[:relation.end()])
            for article, noun in zip(prefix, prefix[1:]):
                if article.value not in _DEFINITE or not direction_of(noun.value):
                    continue
                tail = keys(wording.body[noun.end:relation.end()])
                if tail[-1:] == ("to",) and all(k.endswith("ly") for k in tail[:-1]):
                    return True
    if not label or not direction_of(label[-1]):
        return False
    if not wording.positions():
        return True
    return (len(label) == 2 and label[0] in _DEFINITE or
            len(label) == 1 and any(t.value in _DEFINITE and n.value == label[0]
                                    for t, n in zip(words(wording.body), words(wording.body)[1:])))


def _visible(fact, wording):
    """Locate the reported effect inside its own causal predicate, before all component changes."""
    text = fact.text
    relation = _CAUSE.search(text.lower())
    if not relation or not text[relation.end():].strip():
        raise ValueError("Missing operating attribution for a change")
    prefix = words(text[:relation.end()])
    choices = [(a, b) for a, b in zip(prefix, prefix[1:])
               if a.value in _DEFINITE and direction_of(b.value)]
    if len(choices) != 1 or set(keys(text[:relation.end()])) & {"never", "not", "no", "neither", "without"}:
        raise ValueError("An attributed change needs one affirmative direction")
    first, noun = choices[0]
    if first.start >= relation.start():
        before = keys(text[relation.start():first.start])
        tail = keys(text[noun.end:relation.end()])
        if len(before) != 1 or tail[-1:] != ("to",) or any(not k.endswith("ly") for k in tail[:-1]):
            raise ValueError("Another subject intervenes in the change attribution")
    else:
        between = keys(text[noun.end:relation.start()])
        if first.start or any(k not in {"was", "is", "mainly", "primarily", "largely"} for k in between):
            raise ValueError("Changed subject of an attributed cause")
    phrase = text[first.start:noun.end]
    direction = direction_of(noun.value)
    link = wording.link if isinstance(wording.link, ChangeLink) else None
    if link and (link.direction != direction or keys(link.source_subject) != keys(fact.subject)):
        raise ValueError("Conflicting declared change or source subject")
    if wording.mention in {phrase, text[noun.start:noun.end]}:
        if len(wording.positions()) != 1:
            raise ValueError("Ambiguous visible direction reference")
    elif (link or wording.positions() or keys(wording.mention) != (*keys(fact.subject), noun.value)):
        raise ValueError("Change label does not match the affected subject and direction")
    if not link and (not isinstance(wording.link, str) or wording.link not in {"reference", "name", "paraphrase"}):
        raise ValueError("Invalid relation for a change")
    return Mention(first.start, noun.end, phrase, "reference", "different"), direction, text[relation.end():], link


def _rows(fact, coordinates, observations, direction):
    labels = fact.scope.split(" to ")
    if len(labels) != 2 or not observations or labels[0] == labels[1]:
        raise ValueError("A change requires two displayed observations")
    matches = []
    for pair in coordinates.get(fact.scope, ()):
        if pair.role != Role.COMPARISON or pair.scope != fact.scope or len(set(pair.rows)) != 2:
            raise ValueError("Invalid change comparison")
        rows = [observations.get(i) for i in pair.rows]
        if any(not row or row.id != oid or row.period != label or row.value is None
               or not any(single.rows == (oid,) for single in coordinates.get(label, ()))
               for row, label, oid in zip(rows, labels, pair.rows, strict=True)):
            raise ValueError("Detached change endpoints")
        if all(keys(r.metric_original) == keys(fact.subject) for r in rows):
            matches.append(rows)
    if len(matches) != 1:
        raise ValueError("The change must identify exactly one displayed series")
    rows, = matches
    a, b = rows
    trend = determine_trend_state(a.metric_original, a.value, b.value, a.metric_canonical)
    if trend not in (_UP if direction == "increase" else _DOWN):
        raise ValueError("The attributed direction contradicts the selected observations")
    return rows, trend in _MAGNITUDES


def bind_change(fact, wording, coordinates, observations, pages=()):
    if fact.role != Role.SOURCE or fact.relation != "reported_cause" or not fact.subject.strip():
        raise ValueError("An omitted change subject requires a reported cause")
    mention, direction, cause, link = _visible(fact, wording)
    rows, magnitude = _rows(fact, coordinates, observations, direction)
    proofs = list(reported_changes(fact, rows, direction, magnitude, cause, link,
                                   coordinates, observations, pages))
    if len(proofs) != 1:
        raise ValueError("Need one original comparison and cause for this subject, direction and period pair")
    passage, marker, event, reason, delta, start, end, middle = proofs[0]
    edge = ChangeEvidence(fact.subject, mention, passage, direction, marker, event, reason, delta, start, end, middle)
    return replace(fact, mention=mention, change=edge, rows=(start.observation, end.observation))


def validate_published_change(item, coordinates, observations, pages):
    """Check the bound endpoints and physical excerpt on the final, possibly edited display."""
    owner = item._source_fact
    edge = owner.change
    if (item.description != owner.text or item.scope != owner.scope or owner.mention != edge.visible
            or edge.passage not in owner.passage_ids):
        raise ValueError("Changed reported change owner")
    required = edge.attribution.passages if edge.attribution else (edge.passage,)
    for key in required:
        proof = owner.evidence[owner.passage_ids.index(key)]
        if (not any(q.page == proof.page and proof.text in q.text for q in item.proof_quotes)
                or not any(p.page_number == proof.page and p.text[proof.start:proof.end] == proof.text for p in pages)):
            raise ValueError("Changed reported change evidence")
    if edge.attribution:
        from .exhibit_movement import rebind_movement
        if rebind_movement(owner, coordinates, observations, pages) != owner:
            raise ValueError("Stale attributed movement")
        return
    link = ChangeLink(kind="change", direction=edge.direction, passage=edge.passage, source_subject=edge.subject)
    wording = FullWording(body=owner.text, mention=edge.visible.text, link=link)
    if bind_change(owner, wording, coordinates, observations, pages) != owner:
        raise ValueError("Stale reported change binding")
