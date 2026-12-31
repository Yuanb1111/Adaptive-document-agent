"""Bind a semantic selection to an indivisible, printed and independently checked exhibit."""
from __future__ import annotations

import re
from typing import Iterable

from adaptive_document_agent.models.evidence import SourceEvidence
from adaptive_document_agent.models.observation import Observation
from adaptive_document_agent.models.outline import CategoryChoice, PageDraft

from .figure_sources import Candidate, SCALES, number, plain_label, unit_zh
from .reading import Reading, check_literals


FIGURE_TASK = """
category_options are optional complete original exhibits for this question. Prefer a relevant one
over prose listing the same data. Check its topic, unit, dates, geography, denominator, visual
indentation and every category against original. Use display=chart, rows=[], figure={option: id,
title: a concise Chinese scope label, labels: one short translated name per row IN THE GIVEN ORDER}.
Do not enter numbers, units, IDs, total rows or bullets in labels. Use literal product names if
needed. The renderer sorts AFTER binding. No omissions, inferred gaps or regrouping. If none answers
the question, use figure=null and give the concrete reason in evidence_note. Other grids and text
then follow the ordinary rules. Keep any existing choice intact on edits unless explicitly opened.
For ranking, the chart already shows each first and last amount, original rate with its exact
interval, missing markers, supplied aggregate and unit. Title it with the actual geography and
product class (up to 14 Chinese characters). Prefer the relevant domestic segment comparison.
Use the chart title for the shared market name. Keep just the distinguishing scope of each segment
in its label so that the separate amount and growth rankings remain easy to compare.
Two brief comments can explain competitive status and forecast source, who commissioned it and
what limits it. Do not restate the rows. Distinguish any separately defined market.
For breakdown, check that all entries have one basis and are top-level uses, not nested items.
The ring, centre label and keyed list already show the labelled total, currency, scale, ALL
proportions and corresponding amounts. Give the centre an exact short title such as 预计募集资金净额.
For a reported breakdown, check same_numbers_with_detail before making your selection. These
are IDs of schedules with the same ordered numbers, never evidence of shared meaning. Verify
the exact purpose, denominator, timing and allocation in the originals. If both answer the
question on the same basis, select the detailed ID and label the two levels separately. Use
the shorter version only when a material difference or lack of support rules out the detailed one.
Do not combine independent schedules. If detail_rows
are supplied, verify ALL are the immediate parts of parent_row on the same total basis. Supply
detail_labels in that original order for the second chart, each 2–8 Chinese characters.
Use [] if not applicable. Never add them to the overall amount. Label as planned, not spent.
Use two substantive comments around 55–78 Chinese characters each, or three of 38–52 characters
when different competition, assumptions and risk findings merit separate attention. Explain
the driver, evidence and implications. One-word findings and filler are not analysis. Use a one-line
qualitative headline. The entire visible exhibit, its exact labels and the commentary will be reviewed.
"""


def resolve_figure(choice: CategoryChoice, reading: Reading, allowed=None, kind=None) -> Candidate:
    scope = set(reading.pages) if allowed is None else set(allowed)
    matches = [c for family in ([kind] if kind else ("ranking", "breakdown"))
               for c in reading.figures(family, scope) if c.identifier == choice.option]
    if len(matches) != 1:
        raise ValueError("Choose exactly one original figure ID in this question's supplied pages")
    return matches[0]


def check_figure(section, page: PageDraft, reading: Reading, allowed) -> Candidate:
    choice = page.figure
    c = resolve_figure(choice, reading, allowed, section.category_goal)
    if len(choice.labels) != len(c.items) or len(set(choice.labels)) != len(c.items):
        raise ValueError("Supply one distinct category label per original row in printed order, excluding total")
    extra = choice.detail_labels
    if extra and (len(extra) != len(c.children) or len(set(extra)) != len(extra)):
        raise ValueError("Supply each original detail row label once in source order or use []")
    if not all(plain_label(s) for s in [choice.title, *choice.labels, *extra]):
        raise ValueError("Category labels must be plain text without links, controls or formulas")
    if not re.search(r"[\u3400-\u9fff]", choice.title):
        raise ValueError("Use a concise Chinese description of the chart's exact scope")
    check_literals(choice.title, [reading.passages[k] for k in c.references])
    for label, item in zip(choice.labels, c.items, strict=True):
        check_literals(label, [reading.passages[k] for k in item.source.references])
    for label, item in zip(extra, c.children):
        check_literals(label, [reading.passages[k] for k in item.source.references])
    return c


def figure_refs(page: PageDraft, reading: Reading) -> list[str]:
    return resolve_figure(page.figure, reading).references if getattr(page, "figure", None) else []


def material(c: Candidate, choice: CategoryChoice) -> dict:
    """Share one visible representation between the readers, report, renderer and readback."""
    pairs = list(zip(choice.labels, c.items, strict=True))
    is_ring = c.kind == "breakdown"
    pairs.sort(key=lambda pair: -number(pair[1].rate if is_ring else pair[1].amount))
    unit = unit_zh(c.unit)
    if is_ring:
        columns = ["项目", "占比", f"金额（{unit}）"]
        rows = [[label, row.rate, row.amount] for label, row in pairs]
        note = ("各项金额为约数，分项合计与披露总额存在舍入差异。"
                if sum(number(r.amount) for r in c.items) != number(c.total.amount) else "")
        aggregate = [c.total.amount]
    else:
        columns = ["类别", c.start+" 年", c.end[:-1]+" 年预测", "年复合增速"]
        rows = [[label, row.prior, row.amount, row.rate] for label, row in pairs]
        aggregate = ["合计", c.total.prior, c.total.amount, c.total.rate] if c.total else []
        note = f"年复合增速区间为 {c.interval}，E 表示预测。"
        if any(x in {"NA", "N/A", "-", "—", "–"} for row in [*rows, aggregate] for x in row):
            note += "横杠或 NA 表示原表未列数值。"
    series = choice.title+"占比" if is_ring else f"{choice.title} · {columns[2]}（{unit}）"
    result = dict(kind=c.kind, title=choice.title, series_name=series, unit=unit, basis=c.basis,
                  columns=columns, rows=rows, aggregate=aggregate, note=note)
    if is_ring and choice.detail_labels:
        parent = choice.labels[c.parent_index]
        children = sorted(zip(choice.detail_labels, c.children, strict=True), key=lambda t: -number(t[1].amount))
        result["companion"] = dict(kind="detail", title=parent+" 分项", unit=unit,
            series_name=f"{parent}分项金额（{unit}）", columns=["分项", "占总额", f"金额（{unit}）"],
            rows=[[label, row.rate, row.amount] for label, row in children])
    elif not is_ring:
        # Disclosed CAGRs can cover a different interval from the amounts. Do not derive
        # any rates from the plotted endpoints or substitute zeros for missing categories.
        rates = [(r[0], r[3]) for r in rows if r[3].endswith("%")]
        if len(rates) >= 2 and all(number(r.replace("−", "-")) > 0 for _, r in rates):
            rates.sort(key=lambda t: -number(t[1]))
            missing = [[r[0], r[3]] for r in rows if not r[3].endswith("%")]
            result["companion"] = dict(kind="growth", title="年复合增速", unit="%",
                interval=c.interval, series_name=c.interval+" 年复合增速", missing=missing,
                rows=[[label, "", rate] for label, rate in rates])
    return result


def figure_text(f: dict) -> Iterable[str]:
    yield f["title"]
    yield f["series_name"]
    yield f["unit"]
    for k in ("basis", "note"):
        if f[k]:
            yield f[k]
    yield from f["columns"]
    yield from f["aggregate"]
    for row in f["rows"]:
        yield from row
    if companion := f.get("companion"):
        yield companion["title"]
        yield companion["series_name"]
        yield from companion.get("columns", ())
        if companion.get("interval"):
            yield companion["interval"]
        for row in companion["rows"]:
            yield from (v for v in row if v)


def figure_observations(reading: Reading, page: PageDraft, c: Candidate) -> list[Observation]:
    """Add original observations of the plotted measure only. Do not impute a time period."""
    is_ring = c.kind == "breakdown"
    currency, scale = c.unit.split()
    factor = 1 if is_ring else SCALES[scale][1]
    code = {"HK$": "HKD", "US$": "USD", "RMB": "CNY"}.get(currency, currency)
    result = []
    for i, (label, row) in enumerate(zip(page.figure.labels, c.items, strict=True), 1):
        raw = row.rate if is_ring else row.amount
        proof = SourceEvidence(page=row.source.page, text=row.source.text(reading),
                               row_label=row.original, column_label="%" if is_ring else c.end,
                               extraction_method="digital_text", confidence=1)
        result.append(Observation(
            id=f"printed_{page.key}_{c.identifier}_{i}", evidence=[proof], confidence=1,
            metric_original=page.figure.title, category_dimensions={"category": label},
            dimensions={"schedule": c.identifier}, period=c.end or None,
            raw_value=raw, value=float(number(raw) * factor), unit_scale=factor,
            raw_unit="%" if is_ring else c.unit, unit="percentage" if is_ring else code,
            unit_family="percentage" if is_ring else "currency", currency=None if is_ring else code,
            semantic_type="ratio_share" if is_ring else "monetary_amount",
            display_value=raw, display_unit="%" if is_ring else unit_zh(c.unit)))
    return result


def companion_observations(reading, page, c, graph):
    """Separate the second chart's measurement and provenance from the first chart."""
    growth = graph["kind"] == "growth"
    columns = (dict(zip(page.figure.labels, c.items, strict=True)) if growth else
               dict(zip(page.figure.detail_labels, c.children, strict=True)))
    currency, scale = c.unit.split()
    code = {"HK$": "HKD", "US$": "USD", "RMB": "CNY"}.get(currency, currency)
    factor = 1 if growth else SCALES[scale][1]
    result = []
    for i, (label, _, raw) in enumerate(graph["rows"], 1):
        row = columns[label]
        anchor = row.rate_source if growth else row.source
        if not anchor or raw != (row.rate if growth else row.amount):
            raise ValueError("Second exhibit must have an independent verbatim source")
        proof = SourceEvidence(page=anchor.page, text=anchor.text(reading),
                               row_label=row.original, column_label=c.interval if growth else c.unit,
                               extraction_method="digital_text", confidence=1)
        result.append(Observation(id=f"secondary_{page.key}_{c.identifier}_{i}", evidence=[proof], confidence=1,
            metric_original=graph["title"], category_dimensions={"category": label},
            dimensions={"schedule": c.identifier}, period=c.interval if growth else None,
            raw_value=raw, value=float(number(raw)*factor), unit_scale=factor,
            raw_unit="%" if growth else c.unit, unit="percentage" if growth else code,
            unit_family="percentage" if growth else "currency", currency=None if growth else code,
            semantic_type="growth_rate" if growth else "monetary_amount", display_value=raw, display_unit=graph["unit"]))
    return result
