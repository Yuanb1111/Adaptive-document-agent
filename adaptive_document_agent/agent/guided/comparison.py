"""Test whether apparent duplicates really assert the same fact in a research grid.

An unlabelled peer column and a movement between two dated balances must
never acquire a period by matching another row's caption. Retain both cells,
but withhold unaligned rows from every numeric choice, including marker rows.
"""
from collections import defaultdict
import re

from adaptive_document_agent.document_model import conflicting_groups
from adaptive_document_agent.models import ValidationIssue, ValidationReport
from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from adaptive_document_agent.validation import ExtractionValidator

from .source_blocks import block_lookup, distinct_blocks, scope_lookup, separate_context, statement_owner

_SUBTOTAL = re.compile(r"(?i)sub[ -]?total|小計|小计")
EXCLUDED = "unresolved_comparison_axis"


def _heading(table):
    """Only explicit qualifiers in the printed header. Never a page or table identifier."""
    lines = [" ".join(line.split()) for line in table.raw_header_lines]
    caption = " ".join(lines)
    terms = {}
    basis = re.search(
        r"(?i)\b(?:age?ing|aged) analysis of (?:the |our )?([^:;.]{2,100}?) based on "
        r"([^:;.]{2,110}?)(?= as (?:of|at)\b| for the |[.;:])", caption)
    if basis:
        terms["comparison_subject"] = basis[1]
        terms["comparison_basis"] = basis[2]
    conditional = re.search(
        r"(?i)(?:^|[.!?] )((?:had|if) [^:;.!?]{4,380}?\b(?:would|could) "
        r"(?:have )?be(?:en)?):", caption)
    if conditional:
        terms["conditional_caption"] = conditional[1]
    owners = {owner for line in lines if (owner := statement_owner(line))}
    if len(owners) == 1:
        terms["statement_scope"] = owners.pop()
    if lines and re.fullmatch(r"(?i)[^.:;]{2,80} arising from:", lines[-1]):
        terms["breakdown_heading"] = lines[-1]
    return terms


def _bound(item, table):
    """A renamed, moved or edited cell cannot gain a disambiguating qualification."""
    r, c = item.row_id, item.column_id
    if (not table or r is None or c is None or not 0 <= r < len(table.rows)
            or not 0 < c < len(table.rows[r].cells) or len(item.evidence) != 1):
        return False
    row, source = table.rows[r], item.evidence[0]
    periods = row.column_periods if any(row.column_periods or ()) else table.column_periods
    return (row.page == source.page and source.table_id == table.table_id
            and c < len(table.headers) and table.headers[c] == source.column_label
            and c < len(periods) and periods[c] == item.period
            and row.alignment_status == "resolved" and row.cells[0] == source.row_label
            and row.cells[c] == item.raw_value and item.raw_value.strip()
            and item.raw_value.strip() == source.text.strip())


def _mixed_durations(table):
    """Bare, repeated years below annual and interim headings do not identify a period."""
    periods = [p for p in table.column_periods if p]
    if len(periods) == len(set(periods)) or not all(re.fullmatch(r"(?:19|20)\d\d", p) for p in periods):
        return False
    for i, line in enumerate(table.raw_header_lines):
        if line.split() != periods:
            continue
        scope = " ".join(table.raw_header_lines[max(0, i - 3):i])
        if re.search(r"(?i)\byears? ended\b", scope) and re.search(r"(?i)\bmonths? ended\b", scope):
            return True
    return False


def _repeated_bands(table):
    periods = [p for p in table.column_periods if p]
    for width in range(2, len(periods) // 2 + 1):
        if len(set(periods[:width])) == width and periods[:width] * (len(periods) // width) == periods:
            return True
    return False


def _stubs(table):
    return tuple(" ".join((r.cells[0] or "").split()).casefold() for r in table.rows if r.cells)


def _undated(items, sources, headings):
    """Missing years alone cannot excuse a contradiction in the same printed field."""
    if len(headings) > 1:
        return "incompatible undated column headings"
    if any(any(t.column_periods) for t in sources.values()):
        return None
    if len({_stubs(t) for t in sources.values()}) > 1:
        return "distinct undated grids without a shared period or row structure"
    for item in items:
        table = sources[item.effective_table_id]
        if len(table.headers) <= 2:
            continue
        label = table.rows[item.row_id].cells[0] or ""
        if _SUBTOTAL.fullmatch(label):
            return "undated subtotals without an identified parent"
        if item.row_id + 1 < len(table.rows):
            suffix = table.rows[item.row_id + 1].cells
            if (suffix and suffix[0] and any(suffix[1:]) and not any(suffix[2:])
                    and not any(re.search(r"\d", s or "") for s in suffix)):
                return "a wrapped undated record label"
    return None


def _unmapped(items, tables, lookup, scope):
    """A directly comparable disagreement, including one in a single column, still blocks."""
    cells = set()
    rows = defaultdict(set)
    headings = set()
    sources = {}
    for item in items:
        table = tables.get(item.effective_table_id)
        if not _bound(item, table) or item.value is None:
            return None
        key = item.source_page, table.table_id, item.row_id, item.column_id
        if key in cells:
            return None
        cells.add(key)
        rows[key[:-1]].add(item.column_id)
        headings.add(tuple(table.headers[1:]))
        sources[table.table_id] = table
    if (all(_mixed_durations(t) for t in sources.values())
            and (len(rows) == 1 or len({_stubs(t) for t in sources.values()}) == len(sources) > 1)):
        return "a year repeated under unassigned annual and interim headings"
    if all(len(cols) > 1 for cols in rows.values()) and all(not any(t.column_periods) for t in sources.values()):
        return "different columns without individual period bindings"
    if all(not item.period for item in items):
        if all(len(cols) > 1 for cols in rows.values()):
            return "different columns in an undated row"
        if reason := _undated(items, sources, headings):
            return reason
    if len(rows) == 1 and all(_repeated_bands(t) for t in sources.values()):
        return "parallel period groups without a verified column assignment"
    if all(re.fullmatch(r"\d{4}", o.period or "") for o in items):
        if (all(len(cols) > 1 for cols in rows.values())
                and all(len(set(t.headers[1:])) > 1 for t in sources.values())):
            return "different fields without a unique period column"
        if len(headings) > 1 and all(_SUBTOTAL.fullmatch(o.evidence[0].row_label or "") for o in items):
            return "subtotals under different record headers"
    if all(not any(t.column_periods) or literal_calendar_dates(" ".join(t.raw_header_lines[-1:]))
           for t in sources.values()) and distinct_blocks(items, lookup):
        return "different dated or reporting blocks without a reliable period axis"
    return separate_context(items, tables, scope)


def validate_sources(document, observations):
    """Keep the ordinary validator authoritative for every comparable disagreement."""
    tables = {}
    for page in document.pages:
        for table in page.tables:
            if table.table_id in tables:
                return observations, ExtractionValidator().validate(observations)
            tables[table.table_id] = table
    captions = {key: _heading(t) for key, t in tables.items()}
    # A qualification on only the intact side could split off a corrupted
    # counterpart before the ordinary validator even sees the disagreement.
    if (len({item.id for item in observations}) != len(observations)
            or any(not _bound(item, tables.get(item.effective_table_id))
                   for group in conflicting_groups(observations) for item in group)):
        return observations, ExtractionValidator().validate(observations)
    qualified = []
    for item in observations:
        key = item.effective_table_id
        if captions.get(key) and _bound(item, tables[key]):
            item = item.model_copy(update={"dimensions": {**captions[key], **item.dimensions}})
        qualified.append(item)
    validation = ExtractionValidator().validate(qualified)
    if validation.valid:
        return qualified, validation
    by_id = {item.id: item for item in qualified}
    disputed = [w for w in validation.issues if w.code == "conflicting_values"]
    lookup = block_lookup(document, tables)
    scope = scope_lookup({p.page_number: p for p in document.pages})
    excluded = {}
    diagnostics = []
    for issue in disputed:
        items = [by_id[k] for k in issue.related_ids]
        if reason := _unmapped(items, tables, lookup, scope):
            excluded.update({(item.source_page, item.effective_table_id, item.row_id): reason for item in items})
            diagnostics.append(ValidationIssue(code=EXCLUDED, stage="extraction",
                message=f"{issue.message} Excluded from exhibits due to {reason}. Check the original table.",
                related_ids=issue.related_ids, evidence=[s for item in items for s in item.evidence]))
    if not excluded:
        return qualified, validation
    retained = []
    for item in qualified:
        reason = excluded.get((item.source_page, item.effective_table_id, item.row_id))
        if reason:
            item = item.model_copy(update={
                "validation_status": "ambiguous" if item.validation_status == "valid" else item.validation_status,
                "chartability_status": "invalid", "anomaly_notes": list(dict.fromkeys([*item.anomaly_notes, reason])),
            })
        retained.append(item)
    # Only the excluded comparisons are ineligible. Keep e.g. confidence,
    # missing-value, presentation-sign and unrelated conflict diagnostics.
    report = ValidationReport()
    unaligned = {tuple(d.related_ids) for d in diagnostics}
    for issue in validation.issues:
        if issue.code != "conflicting_values" or tuple(issue.related_ids) not in unaligned:
            report.add(issue)
    for issue in diagnostics:
        report.add(issue)
    return retained, report
