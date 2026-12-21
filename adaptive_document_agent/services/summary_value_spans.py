"""Locate ordered quantities and their local period operands without editing text."""
from dataclasses import dataclass

from .brief_percentage_rows import _PERIOD
from .brief_table_evidence import canonical_quantity
from .executive_brief import _MONEY_QUANTITY, _QUANTITY, _quantities
from .noun_forms import regular_singular
from .relation_spans import words
from .summary_value_context import Span, contexts, forecast_witness, period_keys


@dataclass(frozen=True)
class Occurrence:
    start: int
    end: int
    raw: str
    quantity: tuple[str, str, str]
    basis: str
    periods: tuple[str, ...]
    period_text: str
    before: str
    after: str
    sentence_start: int
    sentence_end: int
    forecast: bool
    period_span: Span | None = None
    forecast_span: Span | None = None
    forecast_inherited: bool = False
    forecast_conflict: bool = False


def _quantified(text, bare):
    """Retain duplicates and signs. Calendar/identifier digits aren't measurements."""
    used = []
    for pattern in (_MONEY_QUANTITY, _QUANTITY):
        for match in pattern.finditer(text):
            raw = match[0].strip()
            left = match.start() + match[0].index(raw)
            right = left + len(raw)
            if any(left < end and right > start for start, end, *_ in used):
                continue
            if left and text[left-1] in '-−+' and raw[0] not in '-−+':
                left -= 1
            if left and text[left-1] == '(' and text[right:right+1] == ')':
                left -= 1
                right += 1
            raw = text[left:right]
            values = _quantities(raw)
            if len(values) != 1:
                continue
            currency, number, unit = canonical_quantity(*next(iter(values)))
            if not currency and not unit and number not in bare:
                continue
            if raw.startswith(('(', '−', '-')):
                number = '-' + number.lstrip('-')
            used.append((left, right, (currency, number, unit)))
    return sorted(used)


def _sentences(text, amounts):
    """Decimal points and grouping symbols inside a quantity are never boundaries."""
    start = 0
    for token in words(text):
        if token.value not in '.;!?。；！？':
            continue
        if token.value == '.' and token.start and text[token.start-1].isdigit() and text[token.end:token.end+1].isdigit():
            continue
        if any(left <= token.start < right for left, right, _ in amounts):
            continue
        yield start, token.end
        start = token.end
    if start < len(text):
        yield start, len(text)


def _basis(after):
    tail = words(after)
    if len(tail) < 2 or tail[0].value not in ('per', '/'):
        return ''
    end = 2
    while end + 1 < len(tail) and tail[end].value in ('/', '-'):
        end += 2
    return ''.join(t.value for t in tail[1:end])


def occurrences(text, bare=()):
    amounts = _quantified(text, bare)
    if not amounts:
        return
    for start, end in _sentences(text, amounts):
        group = [a for a in amounts if start <= a[0] < end]
        if not group:
            continue
        gaps = list(zip([start] + [a[1] for a in group], [a[0] for a in group] + [end], strict=True))
        for index, (amount, context) in enumerate(zip(group, contexts(text, gaps), strict=True)):
            left, right, quantity = amount
            before, after = text[slice(*gaps[index])], text[slice(*gaps[index+1])]
            raw_date = text[slice(*context.period_span)] if context.period_span else ''
            yield Occurrence(left, right, text[left:right], quantity, _basis(after),
                context.periods, raw_date, before, after, start, end, context.forecast_span is not None,
                context.period_span, context.forecast_span, context.forecast_inherited, context.forecast_conflict)


def projected(text):
    witness, conflict = forecast_witness(text, (0, len(text)))
    return witness is not None and not conflict


def names(text):
    return [(regular_singular(w.value) or w.value, w) for w in words(text)
            if w.value.isalpha() and w.value not in {
                'the', 'a', 'an', 'of', 'in', 'by', 'for', 'to', 'from', 'at', 'on', 'with',
                'as', 'it', 'its', 'is', 'was', 'are', 'were', 'and', 'or', 's',
                'reached', 'reach', 'reported', 'expected', 'projected', 'estimated'}]


def identity(text):
    return tuple(key for key, _ in names(text))


def local_prefix(before):
    """A preceding endpoint is not the subject of the next quantity."""
    dates = list(_PERIOD.finditer(before))
    if dates and not names(before[dates[-1].end():]):
        return ''
    return before


def common_subject(claim, source):
    """A legacy link needs shared literal words. Never infer an alias from a value."""
    left, right = names(claim), names(source)
    best = (0, '', '')
    for i, (key, first) in enumerate(left):
        for j, (other, original) in enumerate(right):
            if key != other:
                continue
            n = 1
            while i+n < len(left) and j+n < len(right) and left[i+n][0] == right[j+n][0]:
                n += 1
            # Keep modifiers even when a possessive is realized as a trailing
            # prepositional phrase. A common head alone cannot change its owner.
            a, b = i, j + n
            while a and b < len(right) and left[a-1][0] == right[b][0]:
                a -= 1
                b += 1
            if n + i - a > best[0]:
                best = (n + i - a, claim[left[a][1].start:left[i+n-1][1].end],
                        source[original.start:right[b-1][1].end])
    return best[1:]
