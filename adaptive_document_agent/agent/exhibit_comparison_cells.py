"""Bind named prose and display labels separately, even when two rows print the same amounts."""
from adaptive_document_agent.services.claim_facts import ComparisonSubject, Role, TableCell
from adaptive_document_agent.services.relation_spans import keys

from .exhibit_periods import _column
from .exhibit_physical_row import verify_source_cell
from .exhibit_single import _single_witness, original_series_table


def _display_name(label: tuple[str, ...], noun: tuple[str, ...]) -> bool:
    """A reporting-period suffix may follow the measured noun in a row label."""
    calendar = {"the", "fiscal", "year", "years", "period", "periods", "month", "months", "/", "and", "or"}
    if "for" in label:
        pos = label.index("for")
        tail = set(label[pos+1:])
        if tail <= calendar and tail.intersection({"year", "years", "period", "periods", "month", "months"}):
            label = label[:pos]
    return bool(label and noun[-len(label):] == label)


def _cell(row) -> TableCell:
    return TableCell(row.id, row.column_id, row.period, row.raw_value, None, row.value,
                     row.unit, row.unit_scale, row.currency)


def _corroborate(row, table, observations, pages):
    if (row.unit != "currency" or row.unit_family != row.unit or not row.currency or not row.raw_unit
            or not row.column_id or row.value is None or row.as_of_date or row.period_start
            or row.dimensions.get("column_role") != "amount" or observations.get(row.id) is not row
            or _single_witness(row, observations, pages) != table):
        raise ValueError("The named comparison needs a measured monetary cell")
    verify_source_cell(row, pages, full_table=True)


def _parallel_rows(table, first, named, observations, pages):
    """A separate source row must match the display exactly in every original amount column."""
    selected = (first.row_id, named)
    grid = {}
    for row in observations.values():
        if row.table_id == table.table_id and row.row_id in selected:
            pos = (row.row_id, row.column_id)
            if pos in grid:
                raise ValueError("Duplicate cell in a named comparison")
            grid[pos] = row
    fields = ("period", "period_type", "period_basis", "period_end", "entity", "category_dimensions",
              "unit", "raw_unit", "currency", "unit_scale", "raw_value", "value", "audited_status")
    displayed, sources = [], []
    for column, kind in enumerate(table.column_types):
        if kind != "amount":
            continue
        left, right = (grid.get((index, column)) for index in selected)
        if not left or not right:
            raise ValueError("Missing a corresponding amount in the independently named row")
        for row in (left, right):
            _corroborate(row, table, observations, pages)
        if (any(getattr(left, k) != getattr(right, k) for k in fields)
                or left.entity != first.entity or left.category_dimensions != first.category_dimensions):
            raise ValueError("The source and display rows disagree at an original column")
        displayed.append(_cell(left))
        sources.append(_cell(right))
    return tuple(displayed), tuple(sources)


def comparison_cells(causal, rows, dates, coordinates, observations, pages) -> ComparisonSubject:
    """Retain the selected row, plus an independent witness if the prose names a separate row."""
    first = rows[0]
    table = original_series_table(first, observations, pages)
    noun = keys(causal.reader_noun.text)
    if not _display_name(keys(first.metric_original), noun):
        raise ValueError("The reader noun does not retain the displayed measure")
    names = {keys(causal.subject.text), noun}
    selected = {row.id for row in rows}
    for row in rows:
        for fact in coordinates.get(row.period, ()):
            if fact.role == Role.OBSERVATION:
                oid, = fact.rows
                other = observations.get(oid)
                if not other or other.id != oid or other.period != row.period:
                    raise ValueError("Detached observation in the comparison menu")
                if oid not in selected and keys(other.metric_original) in names:
                    raise ValueError("The reader noun identifies a different displayed measure")
    if (len(table.column_types) != len(table.headers)
            or len(table.column_periods) != len(table.headers)):
        raise ValueError("Incomplete amount column metadata")
    for row, date in zip(rows, dates, strict=True):
        if (row.entity != first.entity or row.category_dimensions != first.category_dimensions
                or row.row_id != first.row_id or row.raw_unit != first.raw_unit):
            raise ValueError("The dated amounts must belong to one measured row")
        _column(row, date, pages)
        _corroborate(row, table, observations, pages)
    display = tuple(_cell(row) for row in rows)
    named, sources = None, ()
    matches = [i for i, row in enumerate(table.rows) if i != first.row_id and row.cells
               and keys(row.cells[0] or "") in names]
    if matches:
        if len(matches) != 1:
            raise ValueError("Several source rows claim the reader noun")
        named, = matches
        display, sources = _parallel_rows(table, first, named, observations, pages)
    return ComparisonSubject(causal.reader_noun, table.page, table.table_id, first.row_id, named, display, sources)
