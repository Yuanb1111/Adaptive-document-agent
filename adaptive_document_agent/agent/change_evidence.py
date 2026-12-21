"""Match a direction to one named, dated change and its own causal attribution."""
from decimal import Decimal, InvalidOperation

from adaptive_document_agent.services.calendar_claims import _DATED_PERIOD, literal_calendar_dates
from adaptive_document_agent.services.claim_facts import ChangeEndpoint, WordingSpan
from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words
from adaptive_document_agent.services.subject_references import _names

from .brief_reported_delta import _DIRECTION_NOUNS
from .chart_operating_timing import _CAUSE, _COORDINATE, _terms
from .operating_evidence import _sentences


def direction_of(noun):
    return next((key for key, pattern in _DIRECTION_NOUNS.items() if pattern.fullmatch(noun)), None)


def _cut(ref, start, end):
    return original(ref, WordingSpan(start, end, ref.text[start:end]))


def _periods(sentence):
    """Find literal labels in physical order, retaining the source's spelling."""
    dates = {}
    for m in _DATED_PERIOD.finditer(sentence.text):
        literal = literal_calendar_dates(m[0])
        if len(literal) == 1:
            dates[m.span()] = literal.pop()
    for m in _COORDINATE.finditer(sentence.text.lower()):
        if not any(a < m.end() and m.start() < b for a, b in dates):
            dates[m.span()] = m[0].replace(" ", "").casefold()
    return [(_cut(sentence, *positions), label) for positions, label in sorted(dates.items())]


def _amount(part, row, magnitude, *, delta=None):
    """Verify a single quoted level or change at its own printed precision."""
    from adaptive_document_agent.services.brief_table_evidence import canonical_quantity
    from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
    from adaptive_document_agent.services.source_amount_literal import source_amount_literal
    matches = list(_MONEY_QUANTITY.finditer(part.text))
    if not matches:
        return None
    if len(matches) != 1 or not source_amount_literal(row):
        raise ValueError("Ambiguous reported endpoint amount")
    m, = matches
    currency, _, scale = canonical_quantity(m["prefix"] or m["suffix"] or "", "", m["unit"].casefold())
    factor = {"thousand": 1000, "million": 10**6, "billion": 10**9, "trillion": 10**12}.get(scale)
    value = Decimal(m["value"].replace(",", ""))
    if m["sign"] in {"-", "−"} or m["open"]:
        value = -value
    exact = Decimal(str(row.value)) if delta is None else delta
    if magnitude and value >= 0:
        exact = abs(exact)
    if (not factor or currency != canonical_quantity(row.currency, "", "")[0]
            or abs(value * factor - exact) > factor * Decimal(5).scaleb(value.as_tuple().exponent-1)):
        raise ValueError("Reported amount disagrees with the displayed comparison")
    return _cut(part, m.start(), m.end())


def _level_value(part, row, magnitude):
    """Match a dimensionless level against its raw cell, retaining its literal source position."""
    if row.unit != "multiple":
        return _amount(part, row, magnitude)
    if not any(c.isdigit() for c in part.text):
        return None
    raw = row.raw_value.strip()
    start = part.text.find(raw)
    end = start + len(raw)
    if (not raw or start < 0 or row.unit_scale != 1 or row.currency
            or keys(part.text[:start])[-1:] not in {("from",), ("to",)}
            or keys(part.text[end:]) not in {("as", "of"), ("as", "at"), ("at",), ("on",), ("for", "the"), ()}
            or any(c.isdigit() for c in part.text[:start])):
        raise ValueError("Unmatched or ambiguous dimensionless comparison level")
    try:
        value = Decimal(raw.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("Invalid dimensionless cell value") from exc
    if not value.is_finite() or value != Decimal(str(row.value)):
        raise ValueError("Dimensionless level differs from the original cell")
    return _cut(part, start, end)


def _endpoints(event, name, rows, magnitude, direction, *, periods=None):
    """Join on the physical measure and both periods. Never take a change from a cause."""
    dates = (_periods(event) if periods is None else
             [(p.source, p.label.replace(" ", "").casefold()) for p in periods])
    if len(dates) != 2:
        return
    labels = [r.period.replace(" ", "").casefold() for r in rows]
    if sorted(label for _, label in dates) != sorted(labels):
        return
    names = list(occurrences(event.text, name))
    if not 1 <= len(names) <= 2:
        return
    full = list(_names(event.text, name))
    for span in names:
        if span not in full and keys(event.text[:span.start])[-1:] not in {("had",), ("has",), ("reported",)}:
            return
    anchors = [original(event, span) for span in names]
    if anchors[0].end > dates[0][0].start:
        return
    if len(anchors) == 2:
        # Two named levels. The change must link them, not either level's components.
        if anchors[1].start < dates[0][0].end or anchors[1].end > dates[1][0].start:
            return
        between = _cut(event, dates[0][0].end-event.start, anchors[1].start-event.start)
    else:
        # One name with a common predicate followed by a from/to pair.
        between = _cut(event, anchors[0].end-event.start, dates[0][0].start-event.start)
    verbs = {"increased": "increase", "decreased": "decrease", "rose": "increase", "fell": "decrease"}
    terms = [(w, direction_of(w.value) or verbs.get(w.value)) for w in words(between.text)]
    hits = [(w, kind) for w, kind in terms if kind]
    if len(hits) != 1 or hits[0][1] != direction:
        return
    marker = hits[0][0]
    delta = None
    if len(names) == 2:
        link = keys(between.text[marker.end:])
        if labels[0] != dates[1][1] or "from" not in link or link[link.index("from")+1:] not in (
                (), ("our",), ("the",), ("its",)):
            return
        delta_text = _cut(between, marker.end, len(between.text))
        difference = abs(Decimal(str(rows[1].value)) - Decimal(str(rows[0].value)))
        delta = _amount(delta_text, rows[0], False, delta=difference)
        if delta is None and any(c.isdigit() for c in delta_text.text):
            return
    else:
        if (labels[0] != dates[0][1] or keys(between.text[:marker.start])
                or "from" not in keys(between.text[marker.end:])
                or "to" not in keys(event.text[dates[0][0].end-event.start:dates[1][0].start-event.start])):
            return
    endpoints = {}
    for i, (date, label) in enumerate(dates):
        row = rows[labels.index(label)]
        anchor = anchors[min(i, len(anchors)-1)]
        start = anchor.end if len(anchors) == 2 or not i else dates[0][0].end
        level = _cut(event, start-event.start, date.start-event.start)
        amount = _level_value(level, row, magnitude)
        if not amount and any(c.isdigit() for c in level.text):
            return
        endpoints[label] = ChangeEndpoint(row.id, row.period, row.raw_value, row.value, anchor, date, amount)
    if bool(endpoints[labels[0]].source_amount) != bool(endpoints[labels[1]].source_amount):
        return
    return _cut(between, marker.start, marker.end), delta, endpoints[labels[0]], endpoints[labels[1]]


def _explanations(proof, direction, name):
    """A cause must be inline or resume this particular change in the next sentence."""
    parts = []
    for part in _sentences(proof.text):
        if parts and parts[-1].text.endswith((";", "；")):
            first = parts[-1].start
            parts[-1] = WordingSpan(first, part.end, proof.text[first:part.end])
        else:
            parts.append(part)
    for i, part in enumerate(parts):
        sentence = original(proof, part)
        cause = _CAUSE.search(sentence.text.casefold())
        if cause:
            yield _cut(sentence, 0, cause.start()), _cut(sentence, cause.start(), len(sentence.text)), None
        elif i+1 < len(parts):
            following = original(proof, parts[i+1])
            cause = _CAUSE.search(following.text.casefold())
            if not cause:
                continue
            intro = words(following.text[:cause.start()])
            if (len(intro) < 2 or intro[0].value not in {"this", "the", "that", "these", "those"}
                    or direction_of(intro[1].value) != direction):
                continue
            tail = tuple(w.value for w in intro[2:])
            named = tail[:1] == ("in",) and tail[1:1+len(name)] == name
            if named:
                tail = tail[1+len(name):]
            if all(k in {"was", "were", "is", "are", "mainly", "primarily", "largely"} for k in tail):
                yield sentence, following, _cut(following, intro[1].start, intro[1].end)


def reported_changes(owner, rows, direction, magnitude, cause_text, link, coordinates, observations, pages):
    from .change_series import series_endpoints
    name = keys(owner.subject)
    for key, proof in zip(owner.passage_ids, owner.evidence, strict=True):
        if not owner.owns(key, proof) or (link and link.passage != key):
            continue
        for event, cause, resumed in _explanations(proof, direction, name):
            if set(keys(event.text)) & {"not", "never", "no", "neither", "without"}:
                continue
            if (set(keys(cause.text)) & {"never", "not", "neither"}
                    or not (_terms(cause_text.casefold()) & _terms(cause.text.casefold()))):
                continue
            pair = series_endpoints(event, name, rows, magnitude, direction, resumed,
                                    coordinates, observations, pages)
            if pair:
                marker, levels = pair
                yield key, marker, event, cause, None, levels[0], levels[-1], tuple(levels[1:-1])
            elif not {"ended", "respectively"}.intersection(keys(event.text)):
                pair = _endpoints(event, name, rows, magnitude, direction)
                if pair:
                    marker, delta, start, end = pair
                    yield key, marker, event, cause, delta, start, end, ()


def check_separate_causes(facts):
    """A shared change noun cannot carry distinct causes across reporting periods."""
    def support(fact, other):
        # Separate passages can continue an explanation with offsets in
        # later sentences. Within one passage, isolate each causal clause.
        proof = fact.evidence[fact.passage_ids.index(fact.change.passage)]
        peer = other.evidence[other.passage_ids.index(other.change.passage)]
        shared = proof.page == peer.page and proof.start < peer.end and peer.start < proof.end
        return _terms((fact.change.source_cause if shared else proof).text.casefold())

    changes = [f for f in facts if f.change]
    for fact in changes:
        for other in changes:
            if fact.scope == other.scope or keys(fact.subject) != keys(other.subject):
                continue
            # Shared terminology provides no evidence of which interval
            # owns a distinguishing detail. Never transfer a peer's proof.
            own, peer = support(fact, other), support(other, fact)
            stated = _terms(fact.text[fact.mention.end:].casefold())
            if stated & (peer - own) and not stated & (own - peer):
                raise ValueError("Distinctive causal evidence belongs to a different reporting interval")
