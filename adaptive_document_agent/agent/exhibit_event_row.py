"""Join a physical table row and a dated attribution without fabricating a composite quote."""
from calendar import month_name
from dataclasses import dataclass
from datetime import date
import re

from adaptive_document_agent.services.claim_facts import EventRow, Reference
from adaptive_document_agent.services.relation_spans import keys, original, words
from adaptive_document_agent.services.source_amount_literal import source_amount_literal

from .change_evidence import _cut
from .exhibit_physical_row import verify_printed_row
from .exhibit_spans import EvidenceSpan
from .operating_evidence import _literal, _row_owner


@dataclass(frozen=True)
class TableContext:
    span: EvidenceSpan
    event: Reference
    row: EventRow


def _one(source, text):
    part = _literal(source.text, text)
    if not part:
        raise ValueError("Missing or repeated literal table evidence")
    return original(source, part)


def _calendar_headers(periods, original_header, declared, event):
    """An inherited date qualifier needs an actual column and the same dated prose.

    A shared prefix may be repeated in a locator. Neither it nor the table's
    headings can supply the actual basis of the attributed observation alone.
    """
    closes = [date.fromisoformat(p) for p in periods]
    if len(set(closes)) != len(closes) or len(closes) < 2:
        raise ValueError("Ambiguous table dates")
    groups = []
    for closing in closes:
        day = (month_name[closing.month].casefold(), str(closing.day), ",")
        if not groups or groups[-1] != day:
            groups.append(day)
    years = tuple(str(d.year) for d in closes)
    qualifier = ("as", "of")
    plain = qualifier + sum(groups, ()) + years
    expanded = sum((qualifier + group for group in groups), ()) + years
    if original_header != plain or declared not in (plain, expanded):
        raise ValueError("The column locator contradicts the physical calendar header")
    if declared != plain:
        tokens = keys(event.text)
        for group in groups[1:]:
            if not any(tokens[i:i+len(group)+2] == qualifier + group for i in range(len(tokens))):
                raise ValueError("Repeated column qualifier has no source in the event")


def _aligned_cells(table, row, coordinates, observations):
    if not row.table_id or row.row_id is None or not 0 <= row.row_id < len(table.rows):
        raise ValueError("Missing table row for a multi-part event")
    physical = table.rows[row.row_id]
    cells = tuple(physical.cells)
    periods = tuple(table.column_periods[1:])
    if (physical.page != table.page or physical.alignment_status != "resolved"
            or len(cells) != len(periods)+1 or not all(cells) or not all(periods)
            or row.column_id is None or not 0 < row.column_id < len(cells)
            or not row.raw_unit or keys(cells[0]) != keys(row.metric_original)):
        raise ValueError("Unverified table row, periods or unit")
    for col, period in enumerate(periods, 1):
        ids = [oid for fact in coordinates.get(period, ()) for oid in fact.rows
               if oid in observations and observations[oid].table_id == table.table_id
               and observations[oid].row_id == row.row_id and observations[oid].column_id == col]
        if len(ids) != 1:
            raise ValueError("The selected table event requires a unique displayed cell per date")
        obs = observations[ids[0]]
        if (obs.id != ids[0] or obs.period != period or obs.raw_value != cells[col]
                or obs.metric_original != row.metric_original or obs.as_of_date not in (None, period)
                or obs.period_end not in (None, period)
                or (obs.currency and not source_amount_literal(obs))
                or (period == row.period and obs.id != row.id)
                or obs.validation_status != "valid" or obs.value is None or obs.anomaly_notes
                or (obs.unit, obs.raw_unit, obs.unit_scale, obs.currency) != (
                    row.unit, row.raw_unit, row.unit_scale, row.currency)
                or not any(e.table_id == row.table_id and e.page == table.page for e in obs.evidence)):
            raise ValueError("Stale event table evidence")
    return cells, periods


def prose_after_table(span, plan, rows, coordinates, observations, pages):
    """Separate an adjacent, fully verified displayed row from the next paragraph."""
    source = span.source
    if len(span.parts) < 2 or span.parts[1][0] != plan.passage:
        return source
    (_, previous), (_, paragraph) = span.parts[:2]
    gap = source.text[previous.end-source.start:paragraph.start-source.start]
    if (not re.fullmatch(r"\s*\n[ \t\r]*\n\s*", gap)
            or not keys(paragraph.text) or keys(paragraph.text)[:len(keys(plan.graph.event))] != keys(plan.graph.event)):
        return source
    row, other = rows
    if (not row.table_id or row.table_id != other.table_id or row.row_id != other.row_id
            or not previous.text.split() or keys(row.metric_original) != keys(plan.display_subject)):
        return source
    tables = [(p, t) for p in pages if p.page_number == source.page for t in getattr(p, "tables", ())
              if t.table_id == row.table_id and t.page == source.page]
    if len(tables) != 1:
        return source
    (page, table), = tables
    if row.row_id is None or not 0 <= row.row_id < len(table.rows):
        return source
    # A similar label, a subset of the cells, or extra prose cannot create
    # a sentence boundary. Both cited passages remain in the fact's evidence.
    raw = table.rows[row.row_id].cells
    if not all(raw) or previous.text.split() != " ".join(raw).split():
        return source
    _aligned_cells(table, row, coordinates, observations)
    verify_printed_row(page, table, row.row_id)
    return _cut(source, paragraph.start-source.start, len(source.text))


def _source(owner, page, row, plan):
    parts = tuple(sorted(((k, ref) for k, ref in zip(owner.passage_ids, owner.evidence, strict=True)
                          if ref.page == page.page_number), key=lambda pair: pair[1].start))
    if not parts or not any(k == plan.passage for k, ref in parts):
        raise ValueError("The dated event must own its cited page")
    # A PDF parser may omit a standalone unit line from its passage catalog.
    # The only allowed gap is that physical unit, corroborated by the cells.
    for (_, a), (_, b) in zip(parts, parts[1:]):
        gap = page.text[a.end:b.start].strip()
        if a.end > b.start or gap and gap != row.raw_unit:
            raise ValueError("A table event cannot skip intervening source material")
    start, end = parts[0][1].start, parts[-1][1].end
    source = Reference(page.page_number, start, end, page.text[start:end])
    unit = _one(source, row.raw_unit)
    without_unit = source.text[:unit.start-start] + source.text[unit.end-start:]
    if keys(plan.evidence) not in (keys(source.text), keys(without_unit)):
        raise ValueError("Incomplete or altered evidence around a table event")
    return EvidenceSpan(source, parts), unit


def bind_event_row(owner, plan, coordinates, observations, pages):
    """Bind each field of an event locator to a different verifiable physical role."""
    oid, = _row_owner(owner.scope, coordinates, owner.subject, observations, plan)
    row = observations[oid]
    found = [(page, table) for page in pages for table in getattr(page, "tables", ())
             if table.table_id == row.table_id and table.page == page.page_number]
    if len(found) != 1:
        raise ValueError("A non-contiguous event needs a unique original table")
    page, table = found[0]
    cells, periods = _aligned_cells(table, row, coordinates, observations)
    span, unit = _source(owner, page, row, plan)
    source = span.source
    text = " ".join(cells)
    body = _one(source, text)
    declared = Reference(0, 0, len(plan.graph.event), plan.graph.event)
    selected = _one(declared, text)
    event = _one(source, declared.text[selected.end:])
    headers = [h for h in table.raw_header_lines if h.strip()]
    if len(headers) < 3 or headers[-1] != row.raw_unit:
        raise ValueError("Missing original table unit header")
    header = _one(source, " ".join(headers[-3:-1]))
    if not header.end <= unit.start < unit.end <= body.start < body.end <= event.start:
        raise ValueError("Mismatched ordering of header, unit, row and event")
    _calendar_headers(periods, keys(header.text), keys(declared.text[:selected.start]), event)
    # Locate by column even when several reported values are identical.
    tokens = words(body.text)
    before = sum(len(words(v)) for v in cells[:row.column_id])
    end = before + len(words(row.raw_value))
    cell = _cut(body, tokens[before].start, tokens[end-1].end)
    if cell.text != row.raw_value:
        raise ValueError("The reported cell lost its literal source value")
    return TableContext(span, event, EventRow(header, unit, body, cell))
