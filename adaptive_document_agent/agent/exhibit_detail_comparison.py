"""Cross-check a signed line against an independently printed positive breakdown."""
from dataclasses import replace
from decimal import Decimal
import re

from adaptive_document_agent.services.claim_facts import DetailComparison
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys, occurrences

from .change_evidence import _amount
from .exhibit_breakdown import _component_row
from .exhibit_causality import _statements, require_fact_start
from .exhibit_comparison_cells import _cell, _corroborate
from .exhibit_continuation import COUNTERWEIGHTS, _adjacent
from .exhibit_periods import _column, mentions
from .exhibit_physical_row import verify_printed_row
from .exhibit_single import _ITEM, _LINK


def _gap(source, left, right):
    if not source.start <= left < right <= source.end:
        raise ValueError("Broken attachment in a numbered attribution")
    return " ".join(source.text[left-source.start:right-source.start].split())


def _roots(causal, proof):
    """Each listed change and each subordinate cause has to cover its own literal slot."""
    event, link, excerpt = causal.event, causal.link, causal.excerpt
    require_fact_start(proof, event)
    statements = _statements(proof)
    sentence = next((s for s in statements if s == excerpt), None)
    following = next(statements, None)
    if (not sentence or not sentence.text.endswith(".") or sentence.start != event.start
            or _gap(sentence, event.end, link.start) != ("" if event.text.endswith(",") else ",")
            or not _LINK.fullmatch(" ".join(link.text.split()))
            or COUNTERWEIGHTS.intersection(keys(sentence.text))
            or following and _adjacent(proof, sentence, following)
            and COUNTERWEIGHTS.intersection(keys(following.text))):
        raise ValueError("Expected a complete direct attribution for the signed breakdown")
    cursor = link.end
    roots = []
    parent = 0
    for b in sorted(causal.graph.branches, key=lambda item: item.reason.start):
        if b.role != "contributes":
            raise ValueError("A counterweight needs separate signed evidence")
        if not b.parent:
            gap = _gap(sentence, cursor, b.reason.start)
            if (not b.measure or b.link != link or not re.fullmatch(
                    (r"; (?:and )?" if roots else "") + _ITEM, gap, re.I)):
                raise ValueError("Every numbered contribution needs its own signed measure and common link")
            roots.append(b)
        else:
            if (b.parent != parent or _gap(sentence, cursor, b.link.start)
                    or _gap(sentence, b.link.end, b.reason.start)
                    or not re.fullmatch(r"(?:(?:mainly|primarily) )?(?:due to|as a result of|resulting from|"
                                        r"because of|arising from|attributable to)", " ".join(b.link.text.split()), re.I)
                    or _MONEY_QUANTITY.search(b.reason.text)):
                raise ValueError("A further explanation must be a separately linked child of its own item")
        cursor, parent = b.reason.end, b.node
    if _gap(sentence, cursor, sentence.end) != ".":
        raise ValueError("Unaccounted material at the end of a numbered disclosure")
    return roots


def _table(name, rows, pages):
    candidates = [(page, table) for page in pages for table in getattr(page, "tables", ())
                  if keys(table.context_label or "") == name and table.table_id != rows[0].table_id
                  and all(row.period in table.column_periods for row in rows)]
    if len(candidates) != 1:
        raise ValueError("The same measure needs a unique, separately labeled breakdown")
    page, table = candidates[0]
    originals = [t for t in page.raw_tables if t.table_id == table.table_id]
    if not table.raw_cells or originals != [table]:
        raise ValueError("The original detail table and all of its headers must agree")
    heading = " ".join(table.raw_header_lines)
    if not any(occurrences(heading, name)):
        raise ValueError("The printed heading must identify the measured series")
    indices = [i for i, row in enumerate(table.rows) if row.cells
               and keys(row.cells[0] or "") in {("total",), ("total", *name), name}]
    if len(indices) != 1:
        raise ValueError("A single printed total must reconcile the two presentations")
    index, = indices
    verify_printed_row(page, table, index, full_table=True)
    return table, index


def _pair(branch, rows, dates, table, index, observations, pages):
    matches = list(_MONEY_QUANTITY.finditer(branch.reason.text))
    if len(matches) != 1 or matches[0]["prefix"] and matches[0]["suffix"]:
        raise ValueError("Each contribution requires its own signed monetary delta")
    amount, = matches
    reason = branch.reason
    prefix = keys(reason.text[:amount.start()])
    suffix = reason.text[branch.measure.end-reason.start:].strip()
    if (prefix not in {(a, branch.direction, "of") for a in ("a", "an", "the")}
            or keys(reason.text[amount.end():branch.measure.start-reason.start]) != ("in",)
            or suffix and not re.fullmatch(r"(?:,\s+which\s+was\s+)?in\s+line\s+with\s+[^;]+", suffix, re.I)):
        raise ValueError("An amount must be attached to its signed measure before any explanation")
    label = keys(branch.measure.text)
    line, cells = _component_row(table, label, table.column_periods.index(rows[0].period))
    if line == index or keys(cells[0]) != label:
        raise ValueError("A listed component requires a separate exact label")
    pair = []
    for row, date in zip(rows, dates, strict=True):
        cols = [i for i, (period, kind) in enumerate(zip(table.column_periods, table.column_types, strict=True))
                if period == row.period and kind == "amount"]
        col, = cols
        detail, = [o for o in observations.values() if o.table_id == table.table_id
                   and o.row_id == line and o.column_id == col]
        _corroborate(detail, table, observations, pages)
        _column(detail, date, pages)
        raw = table.rows[index].cells[col]
        if (detail.value < 0 or not detail.unit_scale
                or not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", raw or "")
                or Decimal(raw.replace(",", ""))*Decimal(str(detail.unit_scale)) != -Decimal(str(row.value))
                or keys(detail.metric_original) != label
                or keys(detail.dimensions.get("table_context") or "") != keys(table.context_label)
                or any(getattr(detail, k) != getattr(row, k) for k in (
                    "period", "period_type", "period_basis", "entity", "category_dimensions", "unit",
                    "raw_unit", "currency", "unit_scale", "audited_status"))):
            raise ValueError("The original detail total must exactly mirror the signed observation")
        pair.append(replace(_cell(detail), total_raw=raw))
    delta = Decimal(str(pair[1].value)) - Decimal(str(pair[0].value))
    if not delta or (delta > 0) != (branch.direction == "increase"):
        raise ValueError("The stated item contradicts its own two table cells")
    _amount(reason, detail, False, delta=abs(delta))
    return pair


def verify_details(causal, proof, rows, observations, pages):
    """Size, sign and dates must agree independently for both totals and every declared change."""
    dates = mentions(causal.event)
    name = keys(rows[0].metric_original)
    if (not name or keys(causal.subject.text) not in {name, ("our", *name), ("the", *name)}
            or len(dates) != 2 or not all(d.closing for d in dates)
            or any(d.label != r.period for d, r in zip(dates, rows, strict=True))):
        raise ValueError("The reported total must own the two complete dated levels")
    roots = _roots(causal, proof)
    table, index = _table(name, rows, pages)
    cells = tuple(cell for b in roots for cell in _pair(b, rows, dates, table, index, observations, pages))
    if len(roots) < 2 or len({cell.observation for cell in cells}) != len(cells):
        raise ValueError("A numbered breakdown needs distinct, independently verified rows")
    return DetailComparison(table.page, table.table_id, index, cells)
