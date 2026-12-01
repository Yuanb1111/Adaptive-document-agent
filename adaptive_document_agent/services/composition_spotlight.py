"""A part-to-whole layout for a planner-selected total and two reconciled source rows."""
from dataclasses import dataclass
from math import isclose

from adaptive_document_agent.models import ChartPlan, Observation
from .composition_data import composition_data
from .financial_formatter import normalize_currency_symbol
from .source_row_composition import SOURCE_ROW
from .presentation_labels import qualify_heading, readable_chart_heading


@dataclass(frozen=True)
class Spotlight:
    total: ChartPlan
    totals: list[Observation]
    stack: ChartPlan
    parts: list[Observation]
    category: str
    shares: tuple[float, float]
    growth_contribution: float | None
    periods: tuple[str, str]
    categories: list[str]


def _source_amounts_match(table, matrix, totals, parts):
    from adaptive_document_agent.extraction.numeric_parser import parse_number
    rows = {}
    total_rows = []
    for row in table.rows:
        label = (row.cells[0] or '').strip() if row.cells else ''
        if label in matrix.categories:
            if label in rows or row.alignment_status != 'resolved':
                return False
            rows[label] = row
        if label.casefold() in {'total', 'grand total', '合计', '总计'}:
            total_rows.append(row)
    if len(total_rows) != 1 or total_rows[0].alignment_status != 'resolved' or set(rows) != set(matrix.categories):
        return False
    for period_index, (period, total) in enumerate(zip(matrix.periods, totals, strict=True)):
        cols = [i for i, (p, kind) in enumerate(zip(table.column_periods, table.column_types))
                if p == period and kind == 'amount']
        if len(cols) != 1:
            return False
        col = cols[0]
        if col >= min(len(table.column_scales), len(table.column_currencies)):
            return False
        scale = table.column_scales[col]
        if scale is None:
            # Older extractions kept the printed column scale on the source cells.
            source_scales = {o.unit_scale for o in parts if o.period == period and o.raw_unit}
            if len(source_scales) != 1 or any(not o.raw_unit for o in parts if o.period == period):
                return False
            scale = source_scales.pop()
        if (scale is None or scale <= 0 or not total.currency or
                normalize_currency_symbol(table.column_currencies[col]) != normalize_currency_symbol(total.currency)):
            return False
        expected = [(rows[name], values[period_index]) for name, values in zip(matrix.categories, matrix.values)]
        for row, value in [(total_rows[0], total.value), *expected]:
            number = parse_number(row.cells[col]) if col < len(row.cells) and row.cells[col] else None
            if number is None or not isclose(number.value * scale, value, rel_tol=1e-10):
                return False
    return True


def select_spotlight(charts, index, document):
    if len(charts) != 3 or any(c.chart_type not in {'line', 'bar'} for c in charts):
        return None
    groups = [[index.get(i) for i in c.observation_ids] for c in charts]
    if any(not 2 <= len(g) <= 5 or any(o is None or o.value is None or not o.evidence
            or o.unit != 'currency' or o.anomaly_notes or o.validation_status != 'valid'
            for o in g) for g in groups):
        return None
    matches = []
    for n, total in enumerate(charts):
        totals = groups[n]
        parts = [o for i, group in enumerate(groups) if i != n for o in group]
        tables = set.intersection(*[{(e.page, e.table_id) for e in o.evidence if e.table_id} for o in parts])
        if len(tables) != 1:
            continue
        page, tid = tables.pop()
        labels = [{e.row_label for o in group for e in o.evidence if (e.page, e.table_id) == (page, tid)}
                  for i, group in enumerate(groups) if i != n]
        if any(len(names) != 1 for names in labels) or labels[0] == labels[1]:
            continue
        table = next((t for p in document.pages if p.page_number == page for t in p.tables if t.table_id == tid), None)
        if table is None:
            continue
        stack = total.model_copy(update=dict(chart_type='stacked_bar', series_dimension=SOURCE_ROW,
            composition_table_id=tid, observation_ids=[o.id for o in parts], total_observation_ids=[]))
        try:
            matrix = composition_data(stack, parts)
        except ValueError:
            continue
        by_period = {o.period: o for o in totals}
        if len(matrix.categories) != 2 or len(by_period) != len(totals) or set(by_period) != set(matrix.periods):
            continue
        ordered = [by_period[p] for p in matrix.periods]
        if (any((o.period_start, o.period_end, o.as_of_date) !=
                (by_period[o.period].period_start, by_period[o.period].period_end, by_period[o.period].as_of_date)
                for o in parts)
                or len({(o.currency, o.entity, o.period_basis, o.period_type, o.audited_status, o.ifrs_status)
                 for o in parts + totals}) != 1 or any(o.value <= 0 for o in ordered)
                or not all(isclose(sum(values), o.value, rel_tol=1e-10)
                           for values, o in zip(zip(*matrix.values), ordered))
                or not _source_amounts_match(table, matrix, ordered, parts)):
            continue
        changes = [(row[0] / ordered[0].value, row[-1] / ordered[-1].value) for row in matrix.values]
        focus = max(range(2), key=lambda i: changes[i][1] - changes[i][0])
        if abs(changes[focus][1] - changes[focus][0]) < .001:
            continue
        increases = [row[-1] - row[0] for row in matrix.values]
        total_increase = ordered[-1].value - ordered[0].value
        contribution = increases[focus] / total_increase if total_increase > 0 and min(increases) >= 0 else None
        matches.append(Spotlight(total, totals, stack, parts, matrix.categories[focus], changes[focus], contribution,
                                 (matrix.periods[0], matrix.periods[-1]), matrix.categories))
    return matches[0] if len(matches) == 1 else None


def draw_spotlight(slide, view, top, bottom, width, commentary):
    from .fourier_brand import DEEP_PURPLE, WHITE
    from .composition_renderer import add_composition_chart
    from .pptx_export import _add_native_chart, _chart_number_format, _panel, _unit_label
    from .slide_compositor import Rect, _lines, _put_text, _put_commentary, MUTED
    from .presentation_style import GUTTER

    total_label = readable_chart_heading(qualify_heading(view.total.title, view.totals))
    left = .55
    inner = width - 2 * left
    hero = inner * .63
    right = left + hero + GUTTER
    side = width - left - right
    detail = len(_lines(commentary, inner - .18, 16)) * 20 / 72 + .16 if commentary else 0
    height = bottom - top - detail
    card_height = 1.82 if view.growth_contribution is not None else 1.55
    card_title = f'{view.category} share'
    if (height < card_height + 1.85 or len(_lines(card_title, side - .36, 16)) != 1
            or len(_lines(total_label, side, 14)) != 1):
        return False
    divisor, scale_label = add_composition_chart(slide, view.stack, view.parts,
                                                 (left, top + .42, hero, height - .50), prefer_source=True)
    stack = slide.shapes[-1]
    stack.name = 'chart:source_composition'
    number_format = _chart_number_format([o.value / divisor for o in view.parts])
    stack.chart.value_axis.tick_labels.number_format = number_format
    if stack.chart.plots[0].has_data_labels:
        for series in stack.chart.series:
            series.data_labels.number_format = number_format
    _put_text(slide, total_label + ' mix  /  ' + _unit_label(view.parts, scale_label),
              Rect(left, top, hero, .36), size=16, bold=True)
    _panel(slide, right, top, side, card_height, fill=DEEP_PURPLE)
    _put_text(slide, card_title, Rect(right+.18, top+.09, side-.36, .31), size=16, bold=True, color=WHITE)
    start, end = view.shares
    _put_text(slide, f'{end:.1%}', Rect(right+.18, top+.40, side-.36, .64), size=35, bold=True, color=WHITE)
    _put_text(slide, f'{view.periods[1]}, up from {start:.1%} in {view.periods[0]}',
              Rect(right+.18, top+1.08, side-.36, .28), size=12, color=WHITE)
    if view.growth_contribution is not None:
        _put_text(slide, f'{view.growth_contribution:.1%} of total growth',
                  Rect(right+.18, top+1.43, side-.36, .28), size=14, bold=True, color=WHITE)
    chart_top = top + card_height + .45
    _, total_scale = _add_native_chart(slide, view.total, view.totals,
                                      (right, chart_top, side, top + height - chart_top - .08), compact=True)
    slide.shapes[-1].name = 'chart:' + view.total.id
    _put_text(slide, total_label + '  /  ' + _unit_label(view.totals, total_scale),
              Rect(right, top+card_height+.07, side, .31), size=14, color=MUTED)
    if commentary:
        _put_commentary(slide, commentary, Rect(left, top+height, inner, detail))
    return True
