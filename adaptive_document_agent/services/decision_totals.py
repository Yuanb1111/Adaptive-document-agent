"""Reconcile printed totals with itemized rows and named, separately reported cells."""
from collections import defaultdict
from decimal import Decimal
import re

from .decision_units import currency_matches
from .financial_formatter import normalize_currency_symbol


def _plain(value):
    return ' '.join((value or '').casefold().split()).strip(' :：')


def _group(table, end):
    """Require a single bounded detail group. Do not consume an earlier subtotal."""
    details = []
    context = getattr(table, 'table_title', None)
    for index in range(end - 1, -1, -1):
        row = table.rows[index]
        if (row.page != table.rows[end].page or row.alignment_status != 'resolved'
                or not row.cells or not row.cells[0]):
            return None
        if all(v is None or not str(v).strip() for v in row.cells[1:]):
            context = row.cells[0]
            break
        if (getattr(row, 'is_subtotal', False) or getattr(row, 'is_deduction', False)
                or re.match(r'^(?:sub[- ]?total|total)\b|^(?:小计|小計|合计|合計|总计|總計)', _plain(row.cells[0]))):
            return None
        details.append(index)
    if not context or len(details) < 2:
        return None
    return context, list(reversed(details))


def _compatible(o, reference, table):
    currency = normalize_currency_symbol(reference.currency)
    return (o.period == reference.period and o.period_type == reference.period_type
            and o.entity == reference.entity and o.unit_scale == reference.unit_scale
            and o.audited_status == reference.audited_status and o.ifrs_status == reference.ifrs_status
            and currency_matches(o, table, currency, reference.unit_scale))


def _reconcile(table, group, row_number, column, cells, named, amount):
    context, detail_rows = group
    row = table.rows[row_number]
    raw = row.cells[column]
    expected = amount(raw) if raw else None
    if expected is None:
        return
    components = []
    for index in detail_rows:
        matches = cells.get((table.table_id, index, column), ())
        if len(matches) != 1:
            return  # Missing, ambiguous and dash cells are not zero.
        components.append(matches[0])
    basis = components[0]
    if not all(_compatible(o, basis, table) for o in components):
        return
    total = sum((amount(o.raw_value) for o in components), Decimal(0))
    if total != expected or total * Decimal(str(basis.unit_scale)) != sum(Decimal(str(o.value)) for o in components):
        return

    owners = {_plain(context), *[_plain(o.parent_section) for o in components if o.parent_section]}
    for o, other in named.get((raw, basis.period), ()):
        other_row = other.rows[o.row_id]
        label = _plain(other_row.cells[0])
        if (other_row.page == row.page or other.table_id == table.table_id
                or label in ('', 'total', 'others', 'other', '合计', '合計')
                or not _compatible(o, basis, other)):
            continue
        if not all(re.search(r'(?<!\w)' + re.escape(label) + r'(?!\w)', owner) for owner in owners):
            continue
        yield o, other, dict(page=row.page, table=table.table_id, row=row_number, column=column,
                             label=row.cells[0], context=context, period=basis.period, raw=raw,
                             scale=basis.unit_scale, unit=basis.raw_unit, sum=str(total),
                             components=[dict(id=x.id, metric=x.metric_original, raw=x.raw_value, row=x.row_id)
                                         for x in components])


def verified_totals(tables, valid, cited, amount):
    """Return witnesses keyed by the existing observation, never add another observation."""
    cells, named = defaultdict(list), defaultdict(list)
    for o, table in valid:
        cells[(table.table_id, o.row_id, o.column_id)].append(o)
        named[(o.raw_value, o.period)].append((o, table))
    for table in tables.values():
        for index, row in enumerate(table.rows):
            if (row.page not in cited or row.alignment_status != 'resolved' or not row.cells
                    or _plain(row.cells[0]) not in {'total', '合计', '合計', '总计', '總計'}):
                continue
            group = _group(table, index)
            if group:
                for j in range(1, len(row.cells)):
                    yield from _reconcile(table, group, index, j, cells, named, amount)
