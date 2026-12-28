"""Resolve explicit cell units without leaking adjacent row declarations."""

import re
from dataclasses import dataclass

from adaptive_document_agent.models.table import ExtractedTable

from .normalizer import UnitDefaults, infer_unit_defaults

_MONEY = r"(?:[A-Z]{1,3}\$|[A-Z]{3}|[$€£¥])\s*\d+(?:,\d{3})*(?:\.\d+)?"
MONEY_BAND = re.compile(r"^(?:Nil|nil|" + _MONEY + r")\s+(?:to|–|—)\s+" + _MONEY + r"(?=\s|$)")


@dataclass(frozen=True)
class CellUnitDefaults(UnitDefaults):
    # Cached column metadata can have inherited the same scoped header as the
    # table metadata. Exclude both when that source belongs to another column.
    allow_column_defaults: bool = True


def standalone_unit_declaration(row) -> UnitDefaults | None:
    """A literal unit heading scopes following rows, unlike another row's unit."""
    if not row.cells or any((cell or '').strip() for cell in row.cells[1:]):
        return None
    label = (row.cells[0] or '').strip()
    defaults = infer_unit_defaults(label)
    if defaults.unit == "compound" and label.strip("()（） ") == defaults.raw_unit:
        return defaults
    # Require the entire heading to be a unit declaration. A metric containing
    # a currency (or a narrative sentence) must never change following rows.
    if not re.fullmatch(r"(?i)\(?\s*(?:in\s+)?(?:(?:thousands?|millions?|billions?)\s+(?:of\s+)?)?"
                        r"(?:RMB|CNY|USD|HKD|EUR|GBP|US\$|HK\$)"
                        r"(?:\s*(?:in\s+)?(?:['’]000s?|thousands?|millions?|billions?))?\s*\)?", label):
        return None
    return defaults if defaults.currency else None


def cell_unit_defaults(table: ExtractedTable, row_index: int, column_label: str | None,
                       column: int | None = None) -> CellUnitDefaults:
    """Prefer a row/column declaration, then an applicable source header.

    Retained source headers also recover qualifiers omitted by older cached
    table metadata. Never search other body rows for a cell's unit.
    """
    row_label = table.rows[row_index].cells[0] or ""
    row_defaults = infer_unit_defaults(row_label)
    column_defaults = infer_unit_defaults(column_label or '')
    if (column is not None and column < len(table.column_types) and table.column_types[column] == 'count'
            and (column_label or '').casefold().startswith('number of ') and MONEY_BAND.fullmatch(row_label)
            and not column_defaults.currency):
        return CellUnitDefaults(unit="count", scale=1, raw_unit=column_label, allow_column_defaults=False)
    # A row-specific currency/denominator overrides table scaling. A bare
    # currency COLUMN still belongs to the explicit table unit declaration.
    if row_defaults.unit == "compound" or row_defaults.currency:
        return CellUnitDefaults(**vars(row_defaults))
    if column and (printed := table.positioned_column_units.get(column)):
        unit = infer_unit_defaults(printed)
        if unit.currency:
            return CellUnitDefaults(unit="currency", currency=unit.currency, scale=1.0, raw_unit=printed,
                                    allow_column_defaults=False)
        if re.fullmatch(r"['’]000", printed) and table.column_types[column] == "count":
            return CellUnitDefaults(unit="count", scale=1000.0, raw_unit=printed, allow_column_defaults=False)
    if column_defaults.unit == "compound" or (column_defaults.currency and column_defaults.scale):
        return CellUnitDefaults(**vars(column_defaults))

    for previous in reversed(table.rows[:row_index]):
        scoped = standalone_unit_declaration(previous)
        if scoped:
            return CellUnitDefaults(**vars(scoped), allow_column_defaults=False)

    from .source_measures import aligned_column_unit
    aligned = aligned_column_unit(table, column)
    if aligned:
        return CellUnitDefaults(**vars(aligned), allow_column_defaults=False)

    scoped_elsewhere = False
    lines = [*table.raw_header_lines, table.unit_header or '']
    scale_only = next((infer_unit_defaults(line) for line in reversed(lines)
        if re.fullmatch(r"(?i)\s*\(?\s*in\s+(?:thousands?|millions?|billions?)(?:\s*,?\s*except\s+(?:for\s+)?percentages)?\s*\)?\s*",line)),None)
    for line in reversed(lines):
        defaults = infer_unit_defaults(line)
        if defaults.unit == "compound":
            return CellUnitDefaults(**vars(defaults), allow_column_defaults=False)
        if not defaults.currency:
            continue
        # "for ASP" qualifies just that column; "except for percentages"
        # remains a table-level declaration. Handle compact PDF text too.
        qualifier = re.search(r"(?:\bfor\s+|for(?=[A-Z]))([A-Za-z][A-Za-z ]*)", line)
        if qualifier and not re.search(r"(?i)except\s*for", line):
            target = re.sub(r"\s+", "", qualifier.group(1)).casefold()
            label = re.sub(r"\s+", "", column_label or "").casefold()
            if target != label:
                scoped_elsewhere = True
                continue
            return CellUnitDefaults(**vars(defaults), allow_column_defaults=False)
        if scale_only and not defaults.scale:
            # Both phrases are literal source header declarations. Preserve
            # their provenance instead of inheriting a nearby narrative scale.
            return CellUnitDefaults(unit=defaults.unit,currency=defaults.currency,
                scale=scale_only.scale,raw_unit=defaults.raw_unit+'; '+next(line for line in reversed(lines)
                    if infer_unit_defaults(line)==scale_only),allow_column_defaults=False)
        return CellUnitDefaults(**vars(defaults), allow_column_defaults=not scoped_elsewhere)

    if scoped_elsewhere:
        return CellUnitDefaults(allow_column_defaults=False)
    if column_defaults.currency and table.default_currency not in (None,column_defaults.currency):
        return CellUnitDefaults(**vars(column_defaults),allow_column_defaults=False)
    retained = infer_unit_defaults(table.default_raw_unit or "")
    if retained.unit == "compound":
        return CellUnitDefaults(**vars(retained), allow_column_defaults=False)
    return CellUnitDefaults(
        unit=table.default_unit,
        currency=table.default_currency,
        scale=table.default_unit_scale,
        raw_unit=table.default_raw_unit,
    )
