"""Prove the dated parent of an explicitly attributed, separately enumerated offset."""
import re

from adaptive_document_agent.services.claim_facts import OffsetContext
from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
from adaptive_document_agent.services.relation_spans import keys

from .change_evidence import _endpoints
from .exhibit_breakdown import _component_row, verify_breakdown
from .exhibit_causality import _statements, locate
from .exhibit_continuation import _adjacent
from .exhibit_periods import _column, mentions
from .exhibit_physical_row import verify_source_cell
from .exhibit_single import original_series_table


_OFFSET = re.compile(r"this (?:was|is) (?:partially|partly) offset by", re.I)
_ITEM = re.compile(r"\((?:\d+|[ivxlcdm]+|[a-z])\)\s+", re.I)
_RESUME = re.compile(r"this (increase|decrease) (?:was|is) (?:(?:primarily|mainly) )?"
                     r"(?:due to|attributable to|driven by) ", re.I)


def _text(value):
    return " ".join(value.split())


def _parent(table, name, rows, observations, pages, dates):
    first, last = rows
    idx, _ = _component_row(table, name, first.column_id)
    if idx == first.row_id or keys(table.rows[idx].cells[0]) != name:
        raise ValueError("The wider measure needs its own exact table label")
    parents = []
    for child, date in zip(rows, dates, strict=True):
        parent, = [r for r in observations.values() if r.table_id == table.table_id
                   and r.column_id == child.column_id and r.row_id == idx]
        for row in (child, parent):
            if (observations.get(row.id) is not row or row.period != date.label or not date.closing
                    or row.unit != "currency" or row.unit_family != row.unit
                    or row.as_of_date not in (None, row.period) or row.period_start
                    or row.period_end not in (None, row.period) or row.value is None
                    or row.dimensions.get("column_role") != "amount" or not row.currency or not row.raw_unit
                    or row.dimensions.get("table_context") != table.context_label
                    or original_series_table(row, observations, pages) != table):
                raise ValueError("Unverified cell in a parent comparison")
            verify_source_cell(row, pages, full_table=True)
            _column(row, date, pages)
        if (keys(parent.metric_original) != name or parent.audited_status != child.audited_status
                or any(getattr(parent, k) != getattr(child, k) or getattr(child, k) != getattr(first, k)
                       for k in ("entity", "period_type", "period_basis", "currency", "raw_unit", "unit_scale"))):
            raise ValueError("The counterweight and its outcome require the same columns and basis")
        parents.append(parent)
    a, b = parents
    if (first.row_id != last.row_id or a.category_dimensions != b.category_dimensions
            or first.category_dimensions != last.category_dimensions or (a.value < 0) != (b.value < 0)
            or (b.value - a.value) * (last.value - first.value) >= 0):
        raise ValueError("The two measured changes do not corroborate an offset")
    return parents


def _item(proof, statement, role, causal):
    """Bind exactly one complete numbered slot, including the cause and its boundary."""
    link = locate(proof, role)
    part = causal.excerpt
    before = proof.text[link.end-proof.start:part.start-proof.start]
    after = proof.text[part.end-proof.start:statement.end-proof.start]
    prefix = part.text[:causal.event.start-part.start]
    branch, = causal.graph.branches
    if (link.start != statement.start or _text(link.text) != _text(role)
            or not link.end < part.start < part.end <= statement.end
            or not _ITEM.fullmatch(prefix)
            or before.strip() and not re.search(r";\s*(?:and\s+)?$", before, re.I)
            or not part.text.endswith((";", ".")) or part.text.endswith(".") and after.strip()
            or part.text.endswith(";") and not re.match(r"\s+(?:and\s+)?\(", after, re.I)
            or branch.parent or branch.role != "contributes" or branch.measure
            or not causal.event.end < branch.link.start < branch.link.end < branch.reason.start
            or not part.text[causal.event.end-part.start:branch.link.start-part.start].isspace()
            or not part.text[branch.link.end-part.start:branch.reason.start-part.start].isspace()
            or not re.fullmatch(r"(?:(?:primarily|mainly) )?(?:arising from|due to|attributable to|"
                                r"resulting from|driven by|because of)", _text(branch.link.text), re.I)
            or branch.reason.end != part.end-1 or causal.anchor != branch.reason):
        raise ValueError("The offset requires a complete, separately explained component")
    return link


def _owns_delta(statement, causal):
    """An item may also be mentioned in a sibling's reason, but cannot own a second delta."""
    targets = []
    name = keys(causal.subject.text)
    for match in _MONEY_QUANTITY.finditer(statement.text):
        tail = statement.text[match.end():]
        if keys(tail)[:1+len(name)] == ("in", *name):
            targets.append(statement.start + match.start())
    return len(targets) == 1 and causal.event.start < targets[0] < causal.subject.start


def offset_interval(proof, causal, rows, observations, pages, window, target):
    """Only a named parent and an unbroken resumption may bridge the intervening sentence."""
    statements = list(_statements(proof))
    i = next((j for j, s in enumerate(statements) if s.start <= causal.event.start < s.end), -1)
    if i < 2 or not _OFFSET.match(_text(statements[i].text)):
        return None
    head, contributing, offset = statements[i-2:i+1]
    if window and window.start == contributing.start:
        return None
    if not target:
        raise ValueError("Missing the author's named parent of an intervening offset")
    subject, role = target
    name = keys(subject)
    resume = _RESUME.match(_text(contributing.text))
    if (not name or not _OFFSET.fullmatch(_text(role)) or not resume
            or (window is not None and head != window)
            or not all(_adjacent(proof, x, y) for x, y in ((head, contributing), (contributing, offset)))
            or any(not s.text.endswith(".") or re.search(r"\n\s*\n", s.text) for s in (head, contributing, offset))
            or not _ITEM.match(_text(contributing.text)[resume.end():])
            or re.search(r"\b(?:if|unless|could|might|would)\b", contributing.text, re.I)
            or mentions(contributing) or mentions(offset)
            or {"never", "without", "not", "unless", "offset", "except"}.intersection(keys(contributing.text))
            or not _owns_delta(offset, causal)):
        raise ValueError("The named outcome must directly govern both lists")
    link = _item(proof, offset, role, causal)
    table = original_series_table(rows[0], observations, pages)
    dates = mentions(head)
    if (table.page != proof.page or len(dates) != 2 or dates[0].label != rows[1].period
            or dates[1].label != rows[0].period or {"not", "if", "unless", "would"}.intersection(keys(head.text))):
        raise ValueError("The parent must supply both original closing dates")
    parents = _parent(table, name, rows, observations, pages, reversed(dates))
    pair = _endpoints(head, name, parents, parents[0].value < 0, resume[1].lower(), periods=dates)
    if not pair or not pair[1]:
        raise ValueError("The named parent must explicitly report the same change and both levels")
    marker, delta, start, end = pair
    prefix = keys(head.text[:end.source_name.start-head.start])
    if (prefix not in {(), ("our",), ("the",), ("we", "had"), ("we", "reported")}
            or (abs(end.value) > abs(start.value)) != (resume[1].lower() == "increase")
            or head.text[dates[1].source.end-head.start:] != "."):
        raise ValueError("The resumed direction must belong to the complete named subject")
    verify_breakdown(head, dates, marker, parents[1], observations, pages)
    return OffsetContext(subject, link, head, contributing, offset, delta, start, end,
                         table.table_id, parents[0].row_id, rows[0].row_id)
