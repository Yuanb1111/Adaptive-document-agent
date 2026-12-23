"""Corroborate one inflected modifier without renaming a single-period event."""
import re

from adaptive_document_agent.services.noun_forms import regular_singular
from adaptive_document_agent.services.relation_spans import keys

from .exhibit_adjoining import _predicate
from .exhibit_adjoining_cells import verify_adjoining_cells
from .exhibit_causality import _direction_kind, _statements
from .exhibit_continuation import _adjacent
from .exhibit_level_evidence import checked_level, printed_levels
from .exhibit_periods import _column, mentions
from .exhibit_series import check_direction


def _prior_levels(statement, marker, row, observations, pages):
    """Cross-check the earlier statement independently. Its levels never become endpoints."""
    periods = mentions(statement)
    amounts = printed_levels(statement, [p.source for p in periods])
    if len(periods) < 2 or len(amounts) != len(periods) or any(p.duration != "FY" for p in periods):
        raise ValueError("The preceding name needs an independently dated series")
    path = []
    cursor = marker.end
    for index, (amount, period) in enumerate(zip(amounts, periods, strict=True)):
        before = keys(statement.text[cursor-statement.start:amount.start-statement.start])
        after = keys(statement.text[amount.end-statement.start:period.source.start-statement.start])
        links = {("from",)} if not index else {("to",), (",", "and", "further", "to"), ("and", "to")}
        if not cursor < amount.start < amount.end < period.source.start or before not in links or after != ("in",):
            raise ValueError("The preceding level must be directly linked to its own date")
        matches = [r for r in observations.values() if r.table_id == row.table_id and r.row_id == row.row_id
                   and r.period == period.label]
        if len(matches) != 1:
            raise ValueError("Missing or ambiguous corroborating column")
        other, = matches
        if (other.metric_original != row.metric_original or other.entity != row.entity
                or other.category_dimensions != row.category_dimensions or other.unit != row.unit
                or not other.column_id or other.column_id >= row.column_id
                or path and other.period <= path[-1].period):
            raise ValueError("The preceding statement must identify the same physical measure")
        _column(other, period, pages)
        checked_level(amount, other, False)
        path.append(other)
        cursor = period.source.end
    tail = statement.text[cursor-statement.start:].strip()
    if tail != "." and (not re.match(r"^,\s+(?:as a result of|due to|because of|owing to)\s", tail, re.I)
                        or any(c.isdigit() for c in tail)
                        or set(keys(tail)) & {"not", "never", "except", "but", "revised", "restated", "excluding"}):
        raise ValueError("A different value or qualification interrupts the identification")
    if path[-1].column_id + 1 != row.column_id or row.period[-4:] <= path[-1].period[-4:]:
        raise ValueError("The named series must immediately precede the selected reporting column")
    verify_adjoining_cells(path, pages)
    check_direction(path, False, _direction_kind(marker.text.casefold()))


def verify_inflected_measure(causal, proof, row, observations, pages, display, declared):
    """Require the full table spelling in the adjacent, cited statement on the same page."""
    label = declared[1:]
    changes = [i for i, (x, y) in enumerate(zip(display, label, strict=True)) if x != y]
    if len(changes) != 1 or not 0 < changes[0] < len(display)-1:
        raise ValueError("Only one internal noun inflection can be corroborated")
    i, = changes
    if (not display[i].isalpha() or not label[i].isalpha()
            or regular_singular(display[i]) != label[i] and regular_singular(label[i]) != display[i]):
        raise ValueError("Unrelated source and table measures")
    statements = list(_statements(proof))
    index = next((j for j, s in enumerate(statements) if s.start == causal.event.start), None)
    if not index:
        raise ValueError("Missing the immediately preceding full measure")
    previous, current = statements[index-1:index+1]
    if (not _adjacent(proof, previous, current) or not previous.text.endswith(".")
            or causal.excerpt.start > previous.start or re.search(r"\n\s*\n", previous.text + current.text)):
        raise ValueError("The corroborating statement must be in the same quoted paragraph")
    name, marker = _predicate(previous, display)
    if keys(name.text) != (declared[0], *display):
        raise ValueError("The adjacent statement must use the same owner and exact displayed name")
    if any(keys(r.metric_original) in (label, display) and r.period == row.period and r.id != row.id
           for r in observations.values()):
        raise ValueError("A competing measure prevents unambiguous binding")
    _prior_levels(previous, marker, row, observations, pages)
