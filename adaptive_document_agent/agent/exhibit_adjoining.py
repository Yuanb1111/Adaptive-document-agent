"""Verify a repeated measure whose preceding comparison supplies the shared endpoint."""
import re

from adaptive_document_agent.services.claim_facts import ChangeEndpoint, SeriesInterval
from adaptive_document_agent.services.decision_units import _UNITS
from adaptive_document_agent.services.relation_spans import keys, occurrences, words

from .change_evidence import _cut
from .exhibit_adjoining_cells import verify_adjoining_cells
from .exhibit_causality import _direction_kind, _link_positions, _statements, require_fact_start
from .exhibit_continuation import _adjacent
from .exhibit_level_evidence import checked_level, printed_levels
from .exhibit_link_coverage import verify_link_coverage
from .exhibit_periods import PeriodMention
from .exhibit_series import _complete_path, check_direction


_YEAR = re.compile(r"\s+in\s+((?:19|20)\d{2})\b", re.I)


def _predicate(event, label):
    """Read the complete subject up to a single affirmative, past-tense predicate."""
    tokens = words(event.text)
    if not tokens or not label:
        raise ValueError("Missing named comparison in the preceding statement")
    start = int(tokens[0].value in {"our", "the"})
    index = start + len(label)
    if (index >= len(tokens) or tuple(t.value for t in tokens[start:index]) != label
            or tokens[index].value not in {"increased", "decreased", "rose", "fell", "grew", "declined"}):
        raise ValueError("Adjoining comparisons must repeat the same complete, unqualified measure")
    verb = tokens[index]
    return _cut(event, 0, tokens[index-1].end), _cut(event, verb.start, verb.end)


def _levels(event, marker, links):
    """Each printed amount must carry its own unit and a physically attached annual label."""
    amounts = printed_levels(event, [])
    if len(amounts) != len(links):
        raise ValueError("Missing or extra measured level in an adjoining comparison")
    dates = []
    cursor = marker.end
    for amount, link in zip(amounts, links, strict=True):
        if keys(event.text[cursor-event.start:amount.start-event.start]) != (link,):
            raise ValueError("The comparison changed its measure or included an unbound qualifier")
        year = _YEAR.match(event.text, amount.end-event.start)
        if not year:
            raise ValueError("Each adjoining level needs an explicit year")
        source = _cut(event, *year.span(1))
        # Only the original column header can supply a fiscal closing date.
        dates.append(PeriodMention(source, "FY" + source.text, None))
        cursor = source.end
    if event.text[cursor-event.start:].strip() not in {"", ",", "."}:
        raise ValueError("Unexpected text after an adjoining comparison")
    return amounts, dates


def adjoining_interval(causal, rows, magnitude, coordinates, observations, pages, proof):
    """The earlier cause remains with its own event. Only its closing level is shared."""
    event = causal.event
    if (causal.graph.origin != "declared" or not causal.explicit_subject or rows[0].unit not in _UNITS
            or causal.marker.end >= event.end or not re.match(
                r"\s+to\s+", event.text[causal.marker.end-event.start:], re.I)):
        return None
    statements = list(_statements(proof))
    index = next((i for i, s in enumerate(statements) if s.start == event.start), None)
    if not index:
        return None
    previous, current = statements[index-1:index+1]
    gap = current.text[event.end-current.start:causal.link.start-current.start]
    if (not _adjacent(proof, previous, current) or not previous.text.endswith(".")
            or re.search(r"\n\s*\n", previous.text + current.text)
            or not causal.excerpt.start <= previous.start < event.start < event.end <= current.end
            or causal.link.start < event.end or gap.strip() not in {"", ","}
            or any(not current.start <= b.link.start < b.reason.end <= current.end
                   for b in causal.graph.branches)):
        raise ValueError("An adjoining comparison requires two consecutive, fully cited statements")
    require_fact_start(proof, event)
    verify_link_coverage(causal, proof)
    first_link = next(_link_positions(previous.text), None)
    prior = _cut(previous, 0, first_link[0]) if first_link else previous
    label = keys(rows[0].metric_original)
    earlier_name, earlier_marker = _predicate(prior, label)
    name, marker = _predicate(event, label)
    if (keys(name.text) != keys(earlier_name.text) or marker != causal.marker
            or keys(causal.explicit_subject) not in (label, keys(name.text))
            or causal.subject.end != name.end):
        raise ValueError("The adjoining statements do not identify the same subject")
    before, dates = _levels(prior, earlier_marker, ("from", "to"))
    if first_link:
        tail = previous.text[first_link[1]:]
        # A cause can repeat its own reporting year. A revision, qualification or
        # another figure cannot silently redefine the level shared by both events.
        remainder = re.sub(r"\bin\s+" + dates[-1].source.text + r"\b", "", tail, flags=re.I)
        if (any(occurrences(tail, label)) or any(c.isdigit() for c in remainder)
                or set(keys(tail)).intersection({
                    "but", "however", "except", "not", "never", "without", "excluding", "incomparable",
                    "restated", "restatement", "revised", "revision", "corrected", "correction"})):
            raise ValueError("An intervening figure or qualification prevents sharing a closing value")
    after, last = _levels(event, marker, ("to",))
    path, dates = _complete_path(dates + last, rows, coordinates, observations, pages)
    if (path[1:] != list(rows) or any(int(b.closing[:4]) != int(a.closing[:4]) + 1
                                     for a, b in zip(dates, dates[1:]))):
        raise ValueError("Only the immediately preceding close can open the selected interval")
    verify_adjoining_cells(path, pages)
    levels = tuple(ChangeEndpoint(row.id, row.period, row.raw_value, row.value, subject, date.source,
                                  checked_level(amount, row, magnitude))
                   for row, subject, date, amount in zip(path, (earlier_name, earlier_name, name),
                                                        dates, before + after, strict=True))
    check_direction(levels[:2], magnitude, _direction_kind(earlier_marker.text.casefold()))
    source = _cut(proof, previous.start-proof.start, event.end-proof.start)
    return SeriesInterval(source, levels, 1, 2, (dates[1].source, dates[2].source), previous)
