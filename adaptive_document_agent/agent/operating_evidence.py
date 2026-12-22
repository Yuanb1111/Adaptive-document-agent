"""Bind a timed cause to its own source sentence and a separately verified display."""
from dataclasses import replace

from adaptive_document_agent.services.calendar_claims import (
    bound_period_dates, literal_calendar_dates, normalized_chinese_dates,
)
from adaptive_document_agent.services.claim_facts import OperatingEvidence, Reference, WordingSpan, tokens
from adaptive_document_agent.services.number_words import cardinal_claim_text
from .chart_operating_timing import (
    OPERATING_WINDOW, _BOUNDARY, _CAUSE, _COMPARISON, reported_coordinates,
)


def _span(text, start, end):
    return WordingSpan(start, end, text[start:end])


def _subref(ref, span):
    return Reference(ref.page, ref.start + span.start, ref.start + span.end, span.text)


def _sentences(text):
    start = 0
    for end in [*(m.end() for m in _BOUNDARY.finditer(text)), len(text)]:
        part = text[start:end]
        if part.strip():
            yield _span(text, start + len(part) - len(part.lstrip()), start + len(part.rstrip()))
        start = end


def _literal(text, phrase):
    """Unique whole tokens in one original span. Keep offsets across PDF line breaks."""
    if phrase and not phrase.isascii() and phrase.lower() == phrase.upper() and any(c.isalpha() for c in phrase):
        pos = text.find(phrase)
        if pos >= 0 and text.rfind(phrase) == pos:
            return _span(text, pos, pos + len(phrase))
    source = [t for t in tokens(text) if t.value != "\n"]
    target = [t.value for t in tokens(phrase) if t.value != "\n"]
    if not target:
        return None
    hits = [i for i, token in enumerate(source) if token.value == target[0]
            and [t.value for t in source[i:i+len(target)]] == target]
    if len(hits) != 1:
        return None
    i, = hits
    return _span(text, source[i].start, source[i+len(target)-1].end)


def _reported_scope(scope, sentence):
    # An end-only explanation must not be printed as a statement about the
    # complete row interval. A different explicit start cannot be discarded.
    text = normalized_chinese_dates(" ".join(sentence.split()))
    dates = reported_coordinates(bound_period_dates(text, literal_calendar_dates(text)).casefold())
    labels = scope.split(" to ")
    normalized = [label.replace(" ", "").casefold() for label in labels]
    if dates == normalized:
        return scope
    if len(labels) == 2 and dates == normalized[-1:]:
        return labels[-1]
    if len(labels) == 1 and len(dates) == 2 and dates[-1:] == normalized:
        return scope
    return None


def _row_owner(scope, coordinates, subject, observations, event):
    """An allowed period string alone is never a comparison or a series identity."""
    labels = scope.split(" to ")
    groups = coordinates.get(scope, ())
    eligible = []
    for fact in groups:
        if (len(fact.rows) != len(labels) or len(set(fact.rows)) != len(labels)
                or not all(any(single.rows == (oid,) for single in coordinates.get(label, ()))
                           for label, oid in zip(labels, fact.rows, strict=True))):
            raise ValueError("Inconsistent operating driver endpoints")
        if observations is not None:
            rows = [observations.get(oid) for oid in fact.rows]
            if any(row is None or row.period != label for row, label in zip(rows, labels, strict=True)):
                raise ValueError("Missing operating driver rows")
            names = set.intersection(*[{o.metric_original, *map(str, o.category_dimensions.values())}
                                       for o in rows])
            if event:
                matches = any(event.display_subject.casefold() == name.casefold() for name in names)
            else:
                matches = any(_literal(subject, name) for name in names if name)
            if not matches:
                continue
        eligible.append(fact.rows)
    if len(eligible) != 1:
        raise ValueError("Operating cause needs one unambiguous displayed series")
    return eligible[0]


def _timed_activity(activity, time):
    # Validate containment on both sides independently: a quarter elsewhere
    # in the sentence is not proof that the activity occurred in that quarter.
    if not activity.start <= time.start < time.end <= activity.end or activity.text == time.text:
        return False
    text = _without_time(activity.text, time, activity.start)
    return not (_CAUSE.search(text) or _COMPARISON.search(text)
                or any(c.isdigit() for c in cardinal_claim_text(text)))


def _without_time(text, time, offset=0):
    """Keep digits in an ordinal time name outside amount checks. No other numbers move."""
    remaining = text[:time.start-offset] + " " + text[time.end-offset:]
    return " ".join(remaining.casefold().split())


def _timed_sentences(ref, timing):
    for span in _sentences(ref.text):
        sentence = _subref(ref, span)
        hits = list(OPERATING_WINDOW.finditer(sentence.text))
        if len(hits) == 1 and hits[0][0].casefold() == timing.casefold():
            yield sentence, _span(sentence.text, *hits[0].span())


def _source_scope(scope, sentence, cause, source_time):
    # A date inside the operating cause must never anchor a measurement.
    boundary = min(cause.start, source_time.start)
    label = _reported_scope(scope, sentence.text[:boundary])
    if label and label == _reported_scope(scope, sentence.text):
        return label


def _declared_source(event, ref, scope):
    """Use the same source proof before authoring and when binding the finished copy."""
    if not OPERATING_WINDOW.fullmatch(event.timing):
        raise ValueError("relation.timing requires only a literal operating half or quarter")
    if not _literal(event.source_activity, event.timing):
        raise ValueError("relation.source_activity must include its own timing")
    candidates = []
    for sentence, source_time in _timed_sentences(ref, event.timing):
        subject = _literal(sentence.text, event.source_subject)
        cause = _literal(sentence.text, event.source_activity)
        if not subject or not cause or subject.end > cause.start or not _timed_activity(cause, source_time):
            continue
        if label := _source_scope(scope, sentence, cause, source_time):
            candidates.append((label, sentence, subject, cause, source_time))
    if len(candidates) != 1:
        raise ValueError("Expected a unique original sentence linking this subject, cause, endpoint and timing")
    return candidates[0]


def check_activity_plan(driver, ref, scope, coordinates, observations):
    """Require the original timed activity and its displayed series before writing."""
    _declared_source(driver.relation, ref, scope)
    _row_owner(scope, coordinates, driver.subject, observations, driver.relation)


def _declared_activity(fact, event, time):
    activity = _literal(fact.text, event.activity)
    if not activity:
        return None
    if fact.mention.link == "name" and not all(
            _literal(fact.subject, label) or _literal(label, fact.subject)
            for label in (fact.mention.text, event.display_subject, event.source_subject)):
        return None
    if fact.mention.end > activity.start or not _timed_activity(activity, time):
        return None
    if not any(part.start <= min(activity.start, time.start) and part.end >= max(activity.end, time.end)
               for part in _sentences(fact.text)):
        return None
    return activity


def bind_operating_evidence(fact, statement, coordinates, observations):
    """Bind before quotation packing. A declared link never falls back to a different proof."""
    from .exhibit_declarations import OperatingCause
    from .operating_legacy import recover_spans

    event = statement.relation if isinstance(statement.relation, OperatingCause) else None
    windows = list(OPERATING_WINDOW.finditer(fact.text))
    if (fact.relation != "reported_cause" or not fact.subject or not fact.mention
            or len(windows) != 1 or _COMPARISON.search(fact.text.casefold())):
        raise ValueError("Expected one qualitative operating time attached to its cause")
    time = _span(fact.text, *windows[0].span())
    if any(c.isdigit() for c in cardinal_claim_text(_without_time(fact.text, time))):
        raise ValueError("Operating timing cannot supply a quantity or another reporting period")
    if event and (event.passage not in statement.passages or event.timing.casefold() != time.text.casefold()):
        raise ValueError("Operating time must identify this driver's own timing and passage")
    if not any(part.start <= time.start < time.end <= part.end
               and part.start <= fact.mention.start < fact.mention.end <= part.end
               for part in _sentences(fact.text)):
        raise ValueError("Detached operating claim")
    rows = _row_owner(fact.scope, coordinates, fact.subject, observations, event)
    candidates = []
    for key, ref in zip(dict.fromkeys(statement.passages), fact.evidence, strict=True):
        if event:
            if key == event.passage:
                scope, sentence, subject, cause, source_time = _declared_source(event, ref, fact.scope)
                if activity := _declared_activity(fact, event, time):
                    candidates.append(OperatingEvidence(
                        fact.scope, scope, key, sentence, _subref(sentence, subject), _subref(sentence, cause),
                        _subref(sentence, source_time), activity, time))
            continue
        for sentence, source_time in _timed_sentences(ref, time.text):
            spans = recover_spans(fact, sentence, time)
            if not spans:
                continue
            subject, cause, activity = spans
            scope = _source_scope(fact.scope, sentence, cause, source_time)
            if not scope:
                continue
            candidates.append(OperatingEvidence(
                fact.scope, scope, key, sentence, _subref(sentence, subject), _subref(sentence, cause),
                _subref(sentence, source_time), activity, time))
    if len(candidates) != 1:
        raise ValueError("Expected a unique original sentence linking this subject, cause, endpoint and timing")
    evidence, = candidates
    return replace(fact, operating=evidence, rows=rows)
