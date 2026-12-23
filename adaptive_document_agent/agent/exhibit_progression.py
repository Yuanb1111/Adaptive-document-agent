"""Corroborate a repeated direction without creating a comparison across reporting bases."""
import re

from adaptive_document_agent.services.relation_spans import keys, occurrences

from .change_evidence import _cut
from .exhibit_adjoining import _levels, _predicate
from .exhibit_adjoining_cells import verify_adjoining_cells
from .exhibit_causality import _direction_kind, _link_positions, _statements
from .exhibit_continuation import _adjacent
from .exhibit_level_evidence import checked_level
from .exhibit_periods import _column
from .exhibit_series import check_direction


def verify_progression(causal, proof, period, row, observations, pages, display, declared):
    """Use the preceding dated assertion as corroboration only, never as a starting value."""
    statements = list(_statements(proof))
    index = next((i for i, s in enumerate(statements) if s.start == causal.event.start), None)
    if not index:
        raise ValueError("A further movement needs the preceding statement")
    previous, current = statements[index-1:index+1]
    if (not _adjacent(proof, previous, current) or not previous.text.endswith(".")
            or causal.excerpt.start > previous.start or causal.excerpt.end < current.end
            or re.search(r"\n\s*\n", previous.text + current.text)):
        raise ValueError("Both statements must be complete in the same cited paragraph")
    link = next(_link_positions(previous.text), None)
    prior = _cut(previous, 0, link[0]) if link else previous
    name, marker = _predicate(prior, display)
    if (keys(name.text) != declared
            or _direction_kind(marker.text.casefold()) != _direction_kind(causal.marker.text.casefold())):
        raise ValueError("The preceding statement must name the same owner, measure and direction")
    if link:
        tail = previous.text[link[1]:]
        if (any(occurrences(tail, display)) or any(c.isdigit() for c in tail)
                or set(keys(tail)) & {"not", "never", "without", "but", "however", "except", "excluding",
                                      "restated", "revised", "corrected", "offset", "incomparable"}):
            raise ValueError("An intervening qualification prevents confirming the prior movement")
    amounts, dates = _levels(prior, marker, ("to",))
    date, = dates
    rows = [r for r in observations.values() if r.table_id == row.table_id and r.row_id == row.row_id
            and r.period == date.label]
    if len(rows) != 1 or row.period[-4:] <= date.label[-4:]:
        raise ValueError("Missing or ambiguous preceding reporting column")
    earlier, = rows
    if (earlier.metric_original != row.metric_original or earlier.entity != row.entity
            or earlier.category_dimensions != row.category_dimensions or earlier.unit != row.unit
            or not earlier.column_id or earlier.column_id + 1 != row.column_id
            or earlier.dimensions.get("column_role") != "amount" or observations.get(earlier.id) is not earlier):
        raise ValueError("The preceding level must occupy the adjoining cell of this measure")
    _column(earlier, date, pages)
    checked_level(amounts[0], earlier, False)
    verify_adjoining_cells([earlier, row], pages, final_period=period)
    if earlier.period_basis == row.period_basis == "FY":
        if row.value is None:
            raise ValueError("Missing closing value for the repeated annual movement")
        check_direction([earlier, row], False, _direction_kind(marker.text.casefold()))
    return earlier
