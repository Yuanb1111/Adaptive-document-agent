"""Bind temporal direction words to observed periods without inventing a pivot."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable

from adaptive_document_agent.models import Observation
from adaptive_document_agent.document_model.period_semantic_validator import extract_period_basis


DirectionSpan = tuple[str, str, int, int]


def nonhistorical_direction(clause: str, start: int, end: int) -> bool:
    """Recognize a maturity idiom or an explicit prospective decision condition."""
    prefix, word, suffix = clause[:start], clause[start:end].casefold(), clause[end:]
    if word in {'fall','falls','fell'} and re.search(
            r'\b(?:as\s+(?:they|it)|(?:obligations?|liabilit(?:y|ies)|payments?|debts?|balances?))\s*$',
            prefix, re.I):
        return bool(re.match(r'\s+due\b(?!\s+to\b)', suffix, re.I))
    # Distinguishing the purpose of expenditure from its unit cost asserts no
    # direction for either measure. A dated result or a separate verb still binds.
    if word in {'growth','expansion'} and re.match(r'\s+from\b', suffix, re.I):
        purpose = re.search(r'\b(?:distinguish|distinguishing)\s+(?:total\s+)?'
            r'(?:spending|funding|investment|expenditure)\s+for\s+(?:[a-z-]+\s+){1,3}$', prefix, re.I)
        if purpose and not re.search(r'\b(?:reported|actual|historical|past|recorded)\b',purpose[0],re.I):
            return True
    # Do not exempt a quantity, a dated comparison, or a separate historical
    # assertion elsewhere in the same sentence. Independent semantic review
    # still decides whether the decision condition is supported.
    if re.search(r'[\d;,]|\b(?:was|were|had|reported|previously|historically|last year)\b', clause, re.I):
        return False
    # A plural change noun can be the object of a hypothetical dependency
    # or the subject of a recurrence question. Keep other verbs independently bound.
    if word in {'increases', 'decreases'} and not re.search(
            r'\b(?:actual|past|prior|previous|recent|recorded|historical|observed|last)\b', clause, re.I):
        if (re.search(r'\b(?:whether|if)\s+(?:[\w-]+\s+){1,6}(?:can|could|would|will)\s+'
                      r'(?:[\w-]+\s+){1,6}without\s+(?:relying|depending)\s+on\s+$', prefix, re.I)
                and re.fullmatch(r'\s+in(?:\s+[\w-]+){1,6}[.!?]?\s*', suffix, re.I)):
            return True
        if (re.search(r'\bwhether\s+(?:[\w-]+\s+){1,5}$', prefix, re.I)
                and re.match(r'\s+(?:will|could|might|would)\s+recur(?=[.!?]?$|\s+or\s+whether\b)', suffix, re.I)):
            return True
    if word in {'growth', 'expansion'}:
        # The object of a prospective ability to fund two activities does not
        # describe a change in the funding source. Do not match a dated target.
        if (re.search(r'\b(?:whether|if)\s+(?:[\w-]+\s+){1,7}(?:can|could|would|will)\s+'
                      r'(?:support|fund|finance|sustain)\s+(?:[\w-]+\s+){1,3}and\s+$', prefix, re.I)
                and re.fullmatch(r'(?:\s+without\s+(?:relying|depending|drawing)\s+on\s+'
                                 r'[\w-]+(?:\s+[\w-]+){0,5})?[.!?]?\s*', suffix, re.I)):
            return True
        # In an attribution to a class of costs, the noun modifies “costs”.
        # Separate actual movement verbs and unqualified growth claims still bind.
        if (re.search(r'\battribut(?:e|es|ed)\b[^.;,]*?\bto\s+(?:(?:[\w-]+\s+){1,3}and\s+)?$', prefix, re.I)
                and re.match(r'\s+(?:costs?|expenses?|expenditures?|spending)\b', suffix, re.I)):
            return True
    # In a prospective question the attributive modifier describes the purpose
    # of spending. Keep any other predicate in the sentence independently bound.
    if (word in {'expansion', 'growth'} and re.search(r'\b(?:whether|if)\s+(?:[\w-]+\s+){0,5}$', prefix, re.I)
            and re.match(r'-related\s+(?:spending|expenditures?|costs?|expenses?|investment|outlays?)\s+'
                         r'(?:could|may|might|will|would|can)\s+\w+', suffix, re.I)):
        return True
    # Explicit preconditions and conditional purposes describe a future test.
    # Keep the historical predicate checks for all other occurrences.
    if (word in {'improvement', 'growth', 'recovery', 'expansion', 'decline', 'deterioration'}
            and re.fullmatch(r'\s*(?:require|seek|look for|wait for)\s+(?:evidence of\s+)?'
                             r'(?:(?:sustained|future|subsequent|continued|further|operating|operational|'
                             r'material|consistent|durable|financial|margin|revenue|cash)\s+){0,3}', prefix, re.I)
            and re.match(r'\s+before\s+\w+ing\b', suffix, re.I)):
        return True
    if (word in {'growth', 'expansion'} and re.search(r'\bfor\s+$', prefix, re.I)
            and re.match(r'\s+only\s+if\b', suffix, re.I)
            and re.match(r'\s*(?:rely on|use|consider|approve|fund)\b', prefix, re.I)):
        return True
    # A prospective ability to meet a need is not a time-series predicate.
    # Match only the attributive noun, never another movement in the clause.
    if (word in {'growth', 'expansion'} and re.fullmatch(r'\s+(?:needs|requirements)\s*[.?!]?', suffix, re.I)
            and re.search(r'\b(?:whether|if)\s+(?:[\w-]+\s+){1,6}(?:can|could|will)\s+'
                          r'(?:cover|meet|fund)\s+(?:[\w-]+\s+){0,4}$', prefix, re.I)):
        return True
    if re.fullmatch(r'\s*(?:the\s+)?(?:stance|assessment|case)\s+would\s+\w+\s+if\s+'
                    r'(?:audited|future|subsequent)\s+(?:results|disclosures)\s+show\b'
                    r'[^.;,]*?\bwithout\s+(?:material\s+)?(?:\w+\s+){0,2}', prefix, re.I):
        return word in {'deterioration','improvement','decline','growth'}
    return (word in {'easing','worsening','improving','deteriorating'} and
            bool(re.fullmatch(r'\s*reassess\s+if\s+(?:subsequent|future)\s+disclosures\s+show\s+'
                              r'(?:those|these|the)\s+\w+\s+(?:(?:easing|worsening|improving|deteriorating)\s+or\s+)?',
                              prefix, re.I)))

_SEQUENCE = re.compile(r"\b(?:then|before|prior to|subsequently)\b", re.I)
_YEAR = r"(?:19|20)\d{2}"
_PERIOD = rf"(?:{_YEAR}-\d{{2}}-\d{{2}}|(?:FY\s*|[1369]M\s*|[12]H\s*|Q[1-4]\s*)?{_YEAR})"
# A repeated predicate may name only an endpoint. Bind its subject so the
# normal scope check can report the missing start of a multi-period comparison.
COORDINATED_DATE_QUALIFIER = re.compile(
    rf"\s+(?:(?:again\s+)?(?:from|between)\b|again\s+(?:in|by|at|to|through|until)\s+{_PERIOD}\b)", re.I,
)
_DATE_PREPOSITION = r"(?:at|on|as\s+of)"
_ASSURANCE_NOTE = r"(?:\s*\((?:un)?audited\))?"
_RANGE = re.compile(
    rf"\b(?:from\s+|between\s+)?(?P<start>{_PERIOD}){_ASSURANCE_NOTE}\s*"
    rf"(?:to|through|until|and|[–-])\s*(?P<end>{_PERIOD})\b", re.I,
)
_VALUE_AT_DATE_RANGE = re.compile(
    rf"\bfrom\s+(?:(?!\bto\b)[^;\n]){{1,100}}?\b{_DATE_PREPOSITION}\s+(?P<start>{_PERIOD}){_ASSURANCE_NOTE}\s+"
    rf"to\s+(?:(?!\bto\b)[^;\n]){{1,100}}?\b{_DATE_PREPOSITION}\s+(?P<end>{_PERIOD})\b",
    re.I,
)
_DATED_SNAPSHOT_RANGE = re.compile(
    rf"\bfrom\s+(?:the\s+)?(?P<start>{_YEAR}-\d{{2}}-\d{{2}})\s+"
    rf"(?:balance(?:\s+sheet)?|snapshot)\s+to\s+(?:the\s+)?"
    rf"(?P<end>{_YEAR}-\d{{2}}-\d{{2}})\s+(?:balance(?:\s+sheet)?|snapshot)\b",
    re.I,
)
_AS_OF_DATE_RANGE = re.compile(
    rf"\bfrom\s+as\s+of\s+(?P<start>{_YEAR}-\d{{2}}-\d{{2}}){_ASSURANCE_NOTE}\s+"
    rf"to\s+as\s+of\s+(?P<end>{_YEAR}-\d{{2}}-\d{{2}})\b", re.I,
)
_DATED_BASELINE_RANGE = re.compile(
    rf"\b(?:was|were)\s+(?P<initial>[\d,(−+\-][^;\n]{{0,60}}?)\s+{_DATE_PREPOSITION}\s+"
    rf"(?P<start>{_PERIOD})\s+and\s+(?:rose|fell|increased|decreased|grew|declined)\s+"
    rf"to\s+(?P<final>[\d,(−+\-][^;\n]{{0,60}}?)\s+{_DATE_PREPOSITION}\s+(?P<end>{_PERIOD})\b", re.I,
)
_VALUE_IN_PERIOD_START = re.compile(
    rf"\bfrom\s+(?P<value>(?:(?!\b(?:to|and)\b)[^;\n]){{1,100}}?)"
    rf"\bin\s+(?P<period>{_PERIOD})\b{_ASSURANCE_NOTE}", re.I,
)
_VALUE_IN_PERIOD_NEXT = re.compile(
    rf"\s+(?P<connector>to|and)\s+"
    rf"(?P<value>(?:(?!\b(?:from|to|and)\b)[^;\n]){{1,100}}?)"
    rf"\bin\s+(?P<period>{_PERIOD})\b{_ASSURANCE_NOTE}", re.I,
)
_REVERSED_VALUE_RANGE = re.compile(
    rf"\bto\s+(?:(?!\b(?:from|to|and)\b)[^;\n]){{1,100}}?"
    rf"\b(?:in|at)\s+(?P<end>{_PERIOD})\s+"
    rf"from\s+(?:(?!\b(?:from|to|and)\b)[^;\n]){{1,100}}?"
    rf"\b(?:in|at)\s+(?P<start>{_PERIOD})\b", re.I,
)
_BY_ENDPOINT = re.compile(rf"\bby\s+(?P<end>{_PERIOD})\b", re.I)
_RUN_ENDPOINT = re.compile(rf"\b(?:by|through|until|at)\s+(?P<end>{_PERIOD})\b", re.I)
_NON_TEMPORAL_BEFORE = re.compile(
    r"\bbefore\s+(?:non[- ]recurring|one[- ]off|exceptional)\s+(?:items|charges|expenses)\b", re.I,
)


@dataclass(frozen=True)
class DirectionScope:
    observations: list[Observation] | None = None
    error: str = ""
    segments: list[list[Observation]] | None = None
    shared_predicate: bool = False

    def individual_scopes(self) -> list[DirectionScope]:
        """Check every explicitly coordinated comparison, never its combined endpoints."""
        if self.segments is None:
            return [self]
        return [DirectionScope(observations=group, shared_predicate=True) for group in self.segments]


def inherited_period_range(component: str, predicate_offset: int, local_context: str) -> tuple[str, str]:
    """Retain an explicit earlier range across coordinated clause boundaries.

    Clause splitting must not turn a dated comparison into a whole-series
    comparison. Only one explicit range in the same sentence can be shared;
    a predicate's own periods always win. No period is taken from the data.
    """
    if re.search(rf"\b{_PERIOD}\b", local_context, re.I):
        return "", ""
    if re.search(r"\bbetween (?:those|these) (?:two )?dates\b", local_context, re.I):
        # An explicit anaphor can refer to the immediately preceding sentence.
        # Require exactly two complete dates there; never borrow data endpoints,
        # scan older sentences, or resolve a multi-period antecedent by guessing.
        boundaries = list(re.finditer(r"[;\r\n]|\.(?!\d)\s+", component[:predicate_offset]))
        if not boundaries:
            return "", "The referenced date pair has no preceding sentence"
        start = boundaries[-2].end() if len(boundaries) > 1 else 0
        previous = component[start:boundaries[-1].start()]
        mentions = list(re.finditer(rf"\b{_PERIOD}\b", previous, re.I))
        dates = [m[0] for m in mentions]
        if (len(dates) != 2 or dates[0] == dates[1]
                or any(not re.fullmatch(rf"{_YEAR}-\d{{2}}-\d{{2}}", date) for date in dates)):
            return "", "The referenced dates do not identify exactly two complete preceding dates"
        return f"from {dates[0]} to {dates[1]}", ""
    prefix = component[:predicate_offset]
    boundaries = list(re.finditer(r"[;\r\n]|\.(?!\d)\s+", prefix))
    if boundaries:
        prefix = prefix[boundaries[-1].end():]
    mentions = list(re.finditer(rf"\b{_PERIOD}\b", prefix, re.I))
    if not mentions:
        return "", ""
    from .enumerated_period_scope import explicit_period_list
    enumeration = explicit_period_list(prefix)
    if enumeration is not None:
        return enumeration[0], ""
    from .dated_level_scope import explicit_dated_levels
    levels = explicit_dated_levels(prefix)
    if levels is not None:
        return levels[0], ""
    ranges = [(r.start(), r.end(), r['start'], r['end'])
              for pattern in (_RANGE, _VALUE_AT_DATE_RANGE, _REVERSED_VALUE_RANGE)
              for r in pattern.finditer(prefix)]
    ranges.extend((start, end, periods[0], periods[-1])
                  for periods, start, end in _value_in_period_runs(prefix))
    if (not ranges or any(not any(start <= m.start() and m.end() <= end for start, end, _, _ in ranges)
                          for m in mentions)):
        return "", "The preceding temporal qualifier does not identify one complete comparison range"
    keys = {(re.sub(r"\s+", "", start).casefold(),
             re.sub(r"\s+", "", end).casefold()) for _, _, start, end in ranges}
    if len(keys) != 1:
        return "", "Several preceding period ranges could qualify this direction word"
    chosen = max(ranges, key=lambda item: item[1])
    # Keep the explicit year-end qualification used by _period_index rather
    # than silently converting bare years into balance-sheet dates.
    qualifier = re.search(r"(?i)(?:year[- ]end(?:\s+of)?|end\s+of\s+(?:the\s+)?year(?:\s+of)?)\s*$",
                          prefix[:chosen[0]])
    start = qualifier.start() if qualifier else chosen[0]
    return prefix[start:chosen[1]], ""


def bind_endpoint_to_explicit_context(
    claim: str, context: str, *, direction_end: int | None = None,
    direction_word: str = "",
) -> str:
    """Use a model-written comparison range to qualify its own endpoint claim.

    The caller must still validate the resulting claim against linked evidence.
    No period is inferred from the observation series here.
    """
    ranges = list(_RANGE.finditer(context))
    if len(ranges) != 1:
        return claim
    if direction_end is None:
        endpoints = list(_BY_ENDPOINT.finditer(claim))
        if len(endpoints) != 1 or len(list(re.finditer(rf"\b{_PERIOD}\b", claim, re.I))) != 1:
            return claim
        endpoint = endpoints[0]
    else:
        # Only the qualifier immediately following the flagged predicate may
        # borrow the question's range. Other predicates keep their own scope.
        endpoint = re.match(rf"\s+(?:by|in)\s+(?P<end>{_PERIOD})\b", claim[direction_end:], re.I)
        if endpoint is None:
            return claim
        endpoint_start, endpoint_end = direction_end + endpoint.start(), direction_end + endpoint.end()
        if len(list(re.finditer(rf"\b{_PERIOD}\b", claim[:endpoint_start].split(",")[-1], re.I))):
            return claim
    bound = ranges[0]
    normal = lambda value: re.sub(r"\s+", "", value).casefold()
    if normal(bound['end']) != normal(endpoint['end']):
        return claim
    if direction_end is None:
        endpoint_start, endpoint_end = endpoint.span()
    # A sign crossing 'between' two observed periods does not claim that the
    # first negative/positive observation occurred in the ending period.
    replacement = (f"between {bound['start']} and {bound['end']}"
                   if direction_word.casefold() in {"turned negative", "turned positive"}
                   else f"from {bound['start']} to {bound['end']}")
    return claim[:endpoint_start].rstrip() + " " + replacement + claim[endpoint_end:]


def context_sign_transition_supported(
    context: str, observations: list[Observation], direction_word: str,
) -> bool:
    """Check a question's explicit endpoints before rebinding a sign claim."""
    if direction_word.casefold() not in {"turned negative", "turned positive"}:
        return True
    ranges = list(_RANGE.finditer(context))
    if len(ranges) != 1:
        return False
    match = ranges[0]
    first = _period_index(match["start"], observations)
    last = _period_index(match["end"], observations)
    if first is None or last is None or first >= last:
        return False
    start_value, end_value = observations[first].value, observations[last].value
    return (start_value > 0 and end_value < 0 if direction_word.casefold() == "turned negative"
            else start_value < 0 and end_value > 0)


def _sequence_between(clause: str, start: int, end: int, metric_spans: list[tuple[int, int]]):
    return next((m for m in _SEQUENCE.finditer(clause, start, end)
                 if not any(a <= m.start() and m.end() <= b for a, b in metric_spans)
                 and not _NON_TEMPORAL_BEFORE.match(clause, m.start())), None)


def _trend_runs(observations: list[Observation], trend: Callable[[Observation, Observation], object]):
    runs: list[tuple[int, int, object]] = []
    for index, (first, last) in enumerate(zip(observations, observations[1:])):
        state = trend(first, last)
        if runs and runs[-1][2] == state:
            runs[-1] = (runs[-1][0], index + 1, state)
        else:
            runs.append((index, index + 1, state))
    return runs


def has_temporal_sequence(clause: str, associations: list[DirectionSpan], metric: str,
                          metric_spans: list[tuple[int, int]]) -> bool:
    return any(a[0] == b[0] == metric and _sequence_between(clause, a[3], b[2], metric_spans)
               for a, b in zip(associations, associations[1:]))


def _period_index(label: str, observations: list[Observation], *, year_end: bool = False) -> int | None:
    from adaptive_document_agent.services.calendar_claims import period_identity
    normalized = period_identity(label)
    matches = []
    for index, obs in enumerate(observations):
        period = period_identity(obs.period or '')
        # A bare year can identify an annual observation, never an interim one.
        if period == normalized or period.removeprefix("fy") == normalized.removeprefix("fy"):
            matches.append(index)
        elif (year_end and re.fullmatch(_YEAR, normalized)
              and obs.period_type in {"balance_sheet_date", "point_in_time"}
              and period == f"{normalized}-12-31"):
            # An explicit year-end qualifier can identify a sourced 31 Dec
            # balance-sheet date. A bare year alone cannot do so.
            matches.append(index)
    return matches[0] if len(matches) == 1 else None


def predicate_conjunctions(clause: str):
    """Find predicate boundaries without splitting explicit period phrases."""
    return [m for m in re.finditer(r"\b(?:and|as)\b", clause, re.I)
            if not (m[0].casefold() == "as" and re.match(r"\s+of\b", clause[m.end():], re.I))
            and not (re.search(rf"\bbetween\s+{_PERIOD}\s*$", clause[:m.start()], re.I)
                     and re.match(rf"\s*{_PERIOD}\b", clause[m.end():], re.I))]


def _separator_bounds(clause: str, left_end: int, right_start: int,
                      metric_spans: list[tuple[int, int]]) -> tuple[int, int] | None:
    # Independent conjuncts own their prefix periods as well as their verbs.
    conjunctions = [m for m in predicate_conjunctions(clause)
                    if left_end <= m.start() and m.end() <= right_start]
    if conjunctions:
        return conjunctions[-1].span()
    temporal = _sequence_between(clause, left_end, right_start, metric_spans)
    if temporal:
        return temporal.span()
    return None


def _group_bounds(clause: str, associations: list[DirectionSpan], position: int,
                  metric_spans: list[tuple[int, int]]) -> tuple[int, int]:
    metric = associations[position][0]
    lo = hi = position
    while lo > 0:
        previous, current = associations[lo - 1], associations[lo]
        if previous[0] != metric or not _sequence_between(clause, previous[3], current[2], metric_spans):
            break
        lo -= 1
    while hi + 1 < len(associations):
        current, following = associations[hi], associations[hi + 1]
        if following[0] != metric or not _sequence_between(clause, current[3], following[2], metric_spans):
            break
        hi += 1
    return lo, hi


def _context_bounds(clause: str, associations: list[DirectionSpan], lo: int, hi: int,
                    metric_spans: list[tuple[int, int]]) -> tuple[int, int]:
    start, end = 0, len(clause)
    if lo > 0 and associations[lo - 1][2:] != associations[lo][2:]:
        separator = _separator_bounds(clause, associations[lo - 1][3], associations[lo][2], metric_spans)
        start = separator[1] if separator else associations[lo][2]
    if hi + 1 < len(associations) and associations[hi][2:] != associations[hi + 1][2:]:
        separator = _separator_bounds(clause, associations[hi][3], associations[hi + 1][2], metric_spans)
        end = separator[0] if separator else associations[hi + 1][2]
    return start, end


def direction_context(clause: str, associations: list[DirectionSpan], direction: DirectionSpan,
                      metric_spans: list[tuple[int, int]]) -> str:
    """Series selection may only use this predicate/group's period qualifiers."""
    lo, hi = _group_bounds(clause, associations, associations.index(direction), metric_spans)
    start, end = _context_bounds(clause, associations, lo, hi, metric_spans)
    return clause[start:end]


def _value_in_period_runs(text: str) -> list[tuple[list[str], int, int]]:
    """Read explicit value/period sequences without inferring a missing endpoint."""
    ranges = []
    for start in _VALUE_IN_PERIOD_START.finditer(text):
        if not re.search(r"\d", start["value"]):
            continue
        current = _VALUE_IN_PERIOD_NEXT.match(text, start.end())
        if (current is None or current["connector"].casefold() != "to"
                or not re.search(r"\d", current["value"])):
            continue
        periods = [start["period"]]
        while True:
            periods.append(current["period"])
            last = current
            following = _VALUE_IN_PERIOD_NEXT.match(text, current.end())
            if following is None or following["connector"].casefold() != "and":
                break
            if not re.search(r"\d", following["value"]):
                periods = []
                break
            current = following
        if not periods:
            continue
        # A later unparsed period joined by "and" leaves the endpoint unclear.
        tail = text[last.end():]
        if (re.match(r"\s+and\b", tail, re.I)
                and not re.match(r"\s+and\s+from\b", tail, re.I)
                and re.search(rf"\b{_PERIOD}\b", tail, re.I)):
            continue
        ranges.append((periods, start.start(), last.end()))
    return ranges


def _value_in_period_ranges(text: str) -> list[tuple[list[str], int]]:
    return [(periods, start) for periods, start, _ in _value_in_period_runs(text)]


def resolve_direction_scope(
    clause: str,
    associations: list[DirectionSpan],
    direction: DirectionSpan,
    observations: list[Observation],
    trend: Callable[[Observation, Observation], object],
    *,
    allow_other_period_bases: bool = False,
    metric_spans: list[tuple[int, int]] | None = None,
    inherited_range: str = "",
) -> DirectionScope:
    """Resolve explicit bounds or an unambiguous ordered sequence.

    Three points and two predicates identify two adjacent comparisons. Longer
    series require either explicit bounds or one unique run per predicate.
    An unresolved temporal claim must not fall back to whole-series endpoints.
    """
    position = associations.index(direction)
    metric, _, start, end = direction
    metric_spans = metric_spans or []
    # Locate temporal groups without crossing another metric's predicate.
    lo, hi = _group_bounds(clause, associations, position, metric_spans)
    local_start, local_end = _context_bounds(clause, associations, position, position, metric_spans)
    local_text = clause[local_start:local_end]
    if inherited_range and not re.search(rf"\b{_PERIOD}\b", local_text, re.I):
        local_text += " " + inherited_range
    from .enumerated_period_scope import enumerated_segments
    segments = enumerated_segments(local_text, observations)
    if segments is not None:
        if not segments:
            return DirectionScope(error='The listed periods are missing, duplicated or not adjacent and chronological')
        return DirectionScope(segments=segments)
    from .dated_level_scope import dated_level_segments
    segments = dated_level_segments(local_text, observations)
    if segments is not None:
        if not segments:
            return DirectionScope(error='The listed raw levels do not bind to their own adjacent chronological dates')
        return DirectionScope(segments=segments)
    # Model prose often places a sourced value before each period, e.g.
    # "from 100 units at 2021-12-31 to 120 units at 2024-10-31" or
    # "from 100 units in FY2021 to 120 in FY2022 and 130 in FY2023".
    # Every stated period must resolve to this metric's linked observations.
    snapshot_ranges = [*_DATED_SNAPSHOT_RANGE.finditer(local_text), *_AS_OF_DATE_RANGE.finditer(local_text)]
    ranges = [([match["start"], match["end"]], match.start()) for match in snapshot_ranges]
    ranges.extend(([match["start"], match["end"]], match.start())
              for match in [*_RANGE.finditer(local_text), *_VALUE_AT_DATE_RANGE.finditer(local_text),
                            *_REVERSED_VALUE_RANGE.finditer(local_text),
                            *_DATED_BASELINE_RANGE.finditer(local_text)])
    ranges.extend(_value_in_period_ranges(local_text))
    if len(ranges) > 1 and allow_other_period_bases:
        basis = extract_period_basis(observations[0].period)
        ranges = [r for r in ranges if all(extract_period_basis(period) == basis
                                           for period in r[0])]
    if ranges:
        if len(ranges) > 1:
            explicit = list(_RANGE.finditer(local_text))
            # "rose from A to B and from C to D" applies the same predicate
            # to each written pair. Nested explanations or unpaired dates do
            # not establish this syntax and must remain unresolved.
            coordinated = (len(explicit) == len(ranges)
                and all(re.match(r"(?:from|between)\b", m[0], re.I) for m in explicit)
                and all(re.fullmatch(r"\s*(?:,\s*(?:and\s*)?|and\s+)",
                                     local_text[a.end():b.start()], re.I)
                        for a, b in zip(explicit, explicit[1:]))
                and all(any(r.start() <= m.start() and m.end() <= r.end() for r in explicit)
                        for m in re.finditer(rf"\b{_PERIOD}\b", local_text, re.I)))
            if not coordinated:
                return DirectionScope(error="Several period ranges qualify the same direction word")
        segments = []
        for periods, range_start in ranges:
            prefix = local_text[:range_start]
            year_end = bool(re.search(r"(?i)\b(?:year[- ]end(?:\s+of)?|end\s+of\s+(?:the\s+)?year(?:\s+of)?)\s*$", prefix))
            indices = []
            for period in periods:
                index = _period_index(period, observations, year_end=year_end)
                if index is None:
                    return DirectionScope(error="The stated period range is missing or not chronological")
                indices.append(index)
            if range_start in {match.start() for match in snapshot_ranges}:
                bounded = observations[indices[0]:indices[-1] + 1]
                if any(point.period_type not in {"balance_sheet_date", "point_in_time"}
                       or point.period_basis not in {"", "generic", "point_in_time"}
                       for point in bounded):
                    return DirectionScope(error="The stated balance/snapshot range does not bind to point-in-time endpoints")
            if any(first >= last for first, last in zip(indices, indices[1:])):
                return DirectionScope(error="The stated period range is missing or not chronological")
            segments.append(observations[indices[0]:indices[-1] + 1])
        return (DirectionScope(observations=segments[0]) if len(segments) == 1
                else DirectionScope(segments=segments))

    period_mentions = list(re.finditer(rf"\b{_PERIOD}\b", local_text, re.I))
    if period_mentions:
        if lo < hi and len(period_mentions) == 1:
            # An ordered pair of predicates can identify unique observed runs.
            # Its own stated endpoint must equal the end of that exact run.
            runs = _trend_runs(observations, trend)
            endpoints = list(_RUN_ENDPOINT.finditer(local_text))
            if len(runs) == hi - lo + 1 and len(endpoints) == 1:
                run_start, run_end, _ = runs[position - lo]
                if _period_index(endpoints[0]["end"], observations) == run_end:
                    return DirectionScope(observations[run_start:run_end + 1])
        if (lo == hi and len(observations) == 2 and len(period_mentions) == 1
                and _period_index(period_mentions[0].group(), observations) == 1):
            # With only two linked observations the named final period has
            # exactly one supported comparison, unlike a multi-year series.
            return DirectionScope(observations)
        return DirectionScope(error="The temporal direction needs explicit start and end periods")
    if lo == hi:
        # An explicit temporal connector with an unbound predicate is unsafe.
        if _sequence_between(clause, end, local_end, metric_spans):
            return DirectionScope(error="The temporal predicates do not have one bound metric")
        return DirectionScope()
    count = hi - lo + 1
    if len(observations) == count + 1:
        index = position - lo
        return DirectionScope(observations[index:index + 2])
    # Consecutive identical semantic trends form a single run. Do not select a
    # subset of runs or collapse an extra reversal to make the sentence fit.
    runs = _trend_runs(observations, trend)
    if len(runs) == count:
        first, last, _ = runs[position - lo]
        return DirectionScope(observations[first:last + 1])
    return DirectionScope(error="The number of temporal predicates does not identify unique observed segments")
