"""Preserve literal dashes in table cells without manufacturing observations."""
from dataclasses import dataclass

from adaptive_document_agent.models import Observation

from .reading import row_span

_DASHES = {"–", "—", "-"}


@dataclass(frozen=True)
class Marker:
    table_id: str
    row_id: int
    column_id: int
    period: str
    raw_value: str
    audited_status: str
    id: None = None
    unit_scale: None = None
    raw_unit: None = None


@dataclass(frozen=True)
class MarkerRow:
    id: str
    page: int
    source: str
    cells: tuple[Marker | Observation, ...]
    signature: tuple
    series: str
    context: str
    unit: str
    chartable: bool = False

    def catalog(self):
        return dict(row=self.id, page=self.page, table=self.source, series=self.series,
                    context=self.context, unit=self.unit, chartable=False, table_only=True,
                    periods=[c.period for c in self.cells], raw=[c.raw_value for c in self.cells],
                    assurance=[c.audited_status for c in self.cells])

    def values(self):
        return []


def _printed_cells(peer, index, row, verified):
    """Only explicit markers may fill a gap. Keep each real cell's original ID and scope."""
    cells = []
    for col in peer.cells:
        raw = (row.cells[col.column_id] or "").strip()
        matches = verified.get((peer.page, peer.source, index, col.column_id), ())
        if raw in _DASHES and not matches:
            cells.append(Marker(peer.source, index, col.column_id, col.period, raw, col.audited_status))
            continue
        if not raw or len(matches) != 1:
            return ()
        original = matches[0]
        if (original.raw_value.strip() != raw or original.period != col.period
                or original.audited_status != col.audited_status or original.currency != col.currency
                or original.unit_scale != col.unit_scale or original.unit_family != col.unit_family):
            return ()
        cells.append(original)
    return tuple(cells)


def attach_markers(choices, tables, source, verified):
    """A complete physical amount grid and its exact printed row are both required."""
    seen = set()
    markers = {}
    counts = {"M": 0, "D": 0}
    for peer in choices.values():
        key = peer.page, peer.source
        if key in seen:
            continue
        table = tables[key]
        cols = [i for i, p in enumerate(table.column_periods) if p]
        if (not table.default_raw_unit or table.default_unit != "currency"
                or not table.default_currency or not table.default_unit_scale
                or [c.column_id for c in peer.cells] != cols
                or any(i >= len(table.column_types) or table.column_types[i] != "amount" for i in cols)
                or any(c.unit_family != "currency" or c.unit_scale != table.default_unit_scale
                       or c.period != table.column_periods[c.column_id]
                       or (c.currency or "").replace("RMB", "CNY") != table.default_currency.replace("RMB", "CNY")
                       for c in peer.cells)):
            continue
        seen.add(key)
        for index, row in enumerate(table.rows):
            if (not row.cells or not row.cells[0] or row.page not in (None, peer.page)
                    or row.is_section_header or any(row.column_periods or ())
                    or len(row.cells) != len(table.column_periods)
                    or not any((row.cells[i] or "").strip() in _DASHES for i in cols)
                    or not row_span(row.cells, source[peer.page])):
                continue
            cells = _printed_cells(peer, index, row, verified)
            if not cells:
                continue
            # Adding a partially populated row must not renumber existing
            # all-marker choices, or the independently numbered numeric rows.
            prefix = "D" if any(c.id is not None for c in cells) else "M"
            counts[prefix] += 1
            address = f"{prefix}{counts[prefix]}"
            markers[address] = MarkerRow(address, peer.page, peer.source, cells, peer.signature,
                                         row.cells[0], table.context_label or "", peer.unit)
    choices.update(markers)


def align_printed_rows(page, rows):
    """Before review, expand an exact numeric selection to its printed form in a chosen table.

    This may restore only literal dashes next to the same observations, never another amount,
    a different physical row or a column not already requested by a peer in the table.
    """
    if page.display != "table" or len(page.rows) < 2 or any(r.row not in rows for r in page.rows):
        return
    selected = [rows[r.row] for r in page.rows]
    target = max(selected, key=lambda row: len(row.cells))
    if all(r.signature == target.signature for r in selected):
        return
    printed = [r for r in rows.values() if isinstance(r, MarkerRow) and r.signature == target.signature]
    aligned = []
    for choice, row in zip(page.rows, selected):
        if row.signature == target.signature:
            aligned.append(choice)
            continue
        if (isinstance(row, MarkerRow) or len(row.cells) >= len(target.cells)
                or (row.page, row.source) != (target.page, target.source)):
            return
        matches = [r for r in printed if tuple(c for c in r.cells if c.id is not None) == row.cells]
        if len(matches) != 1:
            return
        aligned.append(choice.model_copy(update={"row": matches[0].id}))
    page.rows = aligned
