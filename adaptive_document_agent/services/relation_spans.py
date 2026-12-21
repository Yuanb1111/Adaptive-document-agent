"""Exact word sequences in a single field or original passage. No cross-quote joins."""
from .claim_facts import Reference, WordingSpan, tokens


def words(text):
    return [w for w in tokens(text) if w.value != "\n"]


def keys(text):
    return tuple(w.value for w in words(text))


def occurrences(text, phrase):
    if not phrase:
        return
    sequence = words(text)
    values = tuple(w.value for w in sequence)
    for i, word in enumerate(sequence):
        if values[i:i + len(phrase)] == phrase:
            end = sequence[i + len(phrase) - 1].end
            if ((word.start and text[word.start-1] in "-‑") or (end < len(text) and text[end] in "-‑")):
                continue
            yield WordingSpan(word.start, end, text[word.start:end])


def original(ref, span):
    return Reference(ref.page, ref.start + span.start, ref.start + span.end, span.text)


def sentences(ref):
    start = 0
    for word in words(ref.text):
        if word.value in ".;!?。；！？":
            yield Reference(ref.page, ref.start + start, ref.start + word.end, ref.text[start:word.end])
            start = word.end
    if ref.text[start:].strip():
        yield Reference(ref.page, ref.start + start, ref.end, ref.text[start:])


def paired_references(owner, left, right):
    """Require a single physical occurrence of each endpoint within one source statement."""
    for key, proof in zip(owner.passage_ids, owner.evidence, strict=True):
        if not owner.owns(key, proof):
            continue
        for sentence in sentences(proof):
            a = list(occurrences(sentence.text, left))
            b = list(occurrences(sentence.text, right))
            if (len(a) == len(b) == 1 and (a[0].end <= b[0].start or b[0].end <= a[0].start)):
                yield key, original(sentence, a[0]), original(sentence, b[0])
