"""Associate original period and forecast witnesses with individual quantities."""
from dataclasses import dataclass

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS

from .brief_percentage_rows import _PERIOD, _stated_periods
from .calendar_claims import _CHINESE_DATE, _DATED_PERIOD, _ISO_PERIOD, _MONTH_YEAR
from .relation_spans import keys, words


Span = tuple[int, int]


@dataclass(frozen=True)
class ValueContext:
    periods: tuple[str, ...] = ()
    period_span: Span | None = None
    forecast_span: Span | None = None
    forecast_inherited: bool = False
    forecast_conflict: bool = False


def period_keys(text: str) -> tuple[str, ...]:
    return tuple(basis + year for basis, year in _stated_periods(text))


def _coordinates(text: str, gap: Span) -> list[tuple[str, Span]]:
    """Keep individual coordinates, even for repeated years with different durations."""
    start, end = gap
    fragment = text[start:end]
    dates = list(_PERIOD.finditer(fragment))
    if not dates:
        return []
    periods = period_keys(fragment)
    if len(dates) != len(periods):
        raise ValueError('Unresolved period coordinates in measured evidence')
    # A calendar witness includes the day and month and the stated basis.
    # Retain raw coordinates independently from the normalized column key.
    calendar = [m.span() for pattern in (_DATED_PERIOD, _ISO_PERIOD, _MONTH_YEAR, _CHINESE_DATE)
                for m in pattern.finditer(fragment)]
    result = []
    previous = 0
    for label, m in zip(periods, dates, strict=True):
        left, right = next(((a, b) for a, b in calendar if a <= m.start() and m.end() <= b), m.span())
        if not m[1] and label != m[2]:
            prefix = words(fragment[previous:left])
            for token in reversed(prefix):
                if token.value not in MONTH_COUNTS and not token.value.isdigit() and token.value not in {'year', 'years'}:
                    continue
                pos = previous + token.start
                if period_keys(fragment[pos:right]) == (label,):
                    left = pos
                    break
        result.append((label, (start + left, start + right)))
        previous = right
    return result


def _dates(text: str, gaps: list[Span]) -> list[list[tuple[str, Span]]]:
    """Match dates and amounts in physical order, allowing a switch from prefix to suffix."""
    count = len(gaps) - 1
    dated = {i: group for i, gap in enumerate(gaps) if (group := _coordinates(text, gap))}
    if len(dated) == count:
        # A complete pairing of count gaps with count amounts is unique. Each
        # selected gap is immediately before or after the amount of the same rank.
        return list(dated.values())
    if len(dated) == 1:
        index, group = next(iter(dated.items()))
        first, last = group[0][1][1], group[-1][1][0]
        between = set(keys(text[first:last]))
        independent = any(set(keys(text[a:b])) & _INDEPENDENT for a, b in gaps[1:-1])
        if (len(group) == count and (not independent or 0 < index < count
                                    or 'respectively' in keys(text[slice(*gaps[index])]))
                and not between.intersection({'to', 'through', '-', '–', '—', '至'})):
            return [[item] for item in group]
        if index in (0, count) and all(_list_join(text[a:b]) for a, b in gaps[1:-1]):
            return [group] * count
    # Sparse dates must not jump over an unrelated amount. A leading calendar
    # owns its next value. Subsequent dates can only fill an adjacent empty slot.
    owners = [[] for _ in range(count)]
    for index, group in dated.items():
        lead = keys(text[gaps[index][0]:group[0][1][0]])
        if index < count and _CONTRAST.intersection(lead):
            owners[index] = group
        elif index and not owners[index - 1]:
            owners[index - 1] = group
        elif index < count:
            owners[index] = group
        else:
            owners[-1] += group
    return owners


_FORECAST = frozenset({'forecast', 'forecasted', 'estimated', 'projected', 'expected',
                       'forecasting', 'projects', 'forecasts', 'expects', 'estimates'})
_NEGATED = frozenset({'not', 'no', 'never', 'neither', 'without'})
_CONTRAST = frozenset({'but', 'while', 'whereas', 'however'})
_OTHER_ASSERTION = _CONTRAST | {'actual', 'historical', 'reported', 'recorded', 'reached'}
_INDEPENDENT = _OTHER_ASSERTION | {'is', 'are', 'was', 'were', 'had', 'has', 'have'}


def _list_join(text: str) -> bool:
    terms = set(keys(text))
    return bool(terms) and terms <= {',', '，', '、', 'and', 'or', 'to', '–', '-', '及', '和'}


def forecast_witness(text: str, gap: Span) -> tuple[Span | None, bool]:
    """Only a literal projection cue can establish forecast status."""
    start, end = gap
    fragment = text[start:end]
    terms = words(fragment)
    cues = [(w.start, w.end) for w in terms if w.value in _FORECAST]
    cues += [(p, p + len(s)) for s in ('预计', '預計', '预测', '預測') if (p := fragment.rfind(s)) >= 0]
    if not cues:
        return None, False
    left, right = max(cues)
    before = tuple(w.value for w in terms if w.end <= left)
    after = tuple(w.value for w in terms if w.start >= right)
    if set(after).intersection(_OTHER_ASSERTION):
        return None, False
    negated = bool(set(before[-2:] + after).intersection(_NEGATED))
    return (start + left, start + right), negated


def _dependent(text: str, gap: Span, dated: list[tuple[str, Span]], previous: ValueContext) -> bool:
    """A projection can govern a list or a dependent interval ending at its own endpoint."""
    fragment = text[slice(*gap)]
    if _list_join(fragment):
        return True
    # Matching only a year elsewhere in the sentence is insufficient. A range
    # must close on the immediately preceding projection and share its predicate.
    if (len(dated) != 2 or previous.periods != (dated[-1][0],) or not previous.period_span
            or dated[0][0][-4:] > dated[1][0][-4:]
            or keys(text[slice(*previous.period_span)]) != keys(text[slice(*dated[-1][1])])):
        return False
    terms = set(keys(fragment))
    return not terms.intersection(_INDEPENDENT | _NEGATED | {'and', 'or'})


def contexts(text: str, gaps: list[Span]) -> list[ValueContext]:
    """Index one statement. Layout breaks never reset ownership or provide evidence."""
    result = []
    for i, dated in enumerate(_dates(text, gaps)):
        periods = tuple(p for p, _ in dated)
        date_span = (dated[0][1][0], dated[-1][1][1]) if dated else None
        witness, conflict = forecast_witness(text, gaps[i])
        inherited = False
        if witness is None and i:
            parent = result[i - 1]
            if parent.forecast_span and _dependent(text, gaps[i], dated, parent):
                witness, conflict = parent.forecast_span, parent.forecast_conflict
                inherited = True
        result.append(ValueContext(periods, date_span, witness, inherited, conflict))
    return result
