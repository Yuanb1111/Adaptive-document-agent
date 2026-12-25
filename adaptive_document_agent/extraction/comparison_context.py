"""Restore literal table context without changing facts or inferring semantics.

Borderless reconstruction can join a standalone group heading to its first
numeric row. A matching named subtotal and the retained heading provide two
independent source anchors for that group. Table captions can also explicitly
name the subject of otherwise incomplete bucket labels such as "Within a year".
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from adaptive_document_agent.document_model.series import is_generic_metric_label
from adaptive_document_agent.models import Observation
from adaptive_document_agent.models.table import ExtractedTable


def _clean(value: str) -> str:
    return " ".join(value.split()).strip(" :;.")


def _contextual_label(label: str) -> bool:
    # A percentage suffix describes the column, not the missing parent of Others.
    base = label.split(":", 1)[0]
    return is_generic_metric_label(base) or bool(re.match(
        r"(?i)^(?:within|over|under|between|up to|less than|more than)\s+"
        r"(?:\d|one\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b|nine\b|ten\b)",
        base,
    ))


def _qualified_caption(table: ExtractedTable) -> str | None:
    """A date or a generic introduction cannot distinguish otherwise identical rows."""
    if table.table_title and table.table_title in table.raw_context_lines:
        subject = re.fullmatch(
            r"(?i)(?:the\s+)?(?:following\s+table|table\s+below)\s+"
            r"(?:sets?\s+(?:out|forth)|shows?|presents?|provides?)\s+(?:the\s+)?"
            r"(?:details\s+of\s+)?(?:our\s+)?(.+?)"
            r"(?:\s+during\s+[^:：]+)?[:：]", table.table_title)
        if subject:
            topic = re.split(
                r"(?i)\s+(?:for|from|by)\s+(?:the\s+)?(?:(?:reporting|fiscal|financial|track record)\s+)?"
                r"(?:years?|periods?|quarters?|months?|(?:FY)?(?:19|20)\d\d|\d+\s+months?)\b", subject[1])[0]
            if (not re.match(r"(?i)(?:a\s+)?summary\s+of\b", topic)
                    and re.search(r"(?i)\b(?:for|from|by|of our)\s+\w", topic)):
                return _clean(topic)
    return None


def _caption_subject(table: ExtractedTable) -> str | None:
    """Copy an explicit caption subject, never use table/page IDs as meaning."""
    if qualified := _qualified_caption(table):
        return qualified
    caption = " ".join([*table.raw_context_lines, *table.raw_header_lines])
    movement = movement_subject(caption)
    if movement:
        return movement
    match = re.search(
        r"(?i)\b(?:following\s+)?table\s+(?:sets?\s+forth|shows?|presents?|provides?)\s+"
        r"(?:an?\s+)?(?:aging\s+analysis|breakdown|distribution|summary|details|analysis)\s+of\s+"
        r"(?:our\s+|the\s+)?(?P<subject>.+?)"
        r"(?=\s+(?:based\s+on|as\s+of|for\s+the|during)\b|[.;]|$)",
        caption,
    )
    if not match:
        return None
    subject = _clean(match.group("subject"))
    # A truncated caption without a boundary is not a reliable subject.
    if not subject or len(subject) > 120 or re.search(r"\b(?:19|20)\d{2}\b", subject):
        return None
    return subject


def movement_subject(text):
    """An explicit schedule title, not a guess from matching amounts."""
    matches = list(re.finditer(
        r"(?i)\b(?:movements?|changes?)\s+(?:of|in)\s+([^:;.]{2,120}?)\s+"
        r"(?:is|are)\s+(?:as\s+)?(?:below|follows)\s*:", text))
    return _clean(matches[-1][1]) if matches else None


def paired_schedule_context(tables):
    """Use a literal title for consecutive parallel presentations on one page."""
    from .reporting_scope import literal_reporting_scope
    for left, right in zip(tables, tables[1:]):
        if (not left.raw_body_lines or not right.raw_header_lines
                or left.page != right.page or left.column_periods != right.column_periods
                or len(left.rows) < 2 or len(left.rows) != len(right.rows)
                or not literal_reporting_scope(left.context_label)
                or not literal_reporting_scope(right.context_label)
                or left.context_label == right.context_label
                or left.raw_body_lines[-1] not in right.raw_header_lines
                or _caption_subject(right)):
            continue
        if [r.cells[0] for r in left.rows] != [r.cells[0] for r in right.rows]:
            continue
        lines = [*left.raw_context_lines, *left.raw_header_lines]
        for end in range(1, len(lines)+1):
            if movement_subject(" ".join(lines[:end])):
                start = max(i for i in range(end) if movement_subject(" ".join(lines[i:end])))
                right.raw_context_lines.extend(lines[start:end])
                break


def _first_group_heading(table: ExtractedTable, first_label: str) -> str:
    """Find the header tail after removing an exactly retained wrapped label.

    The first numeric row can start on the preceding source line. That line is
    still in raw_header_lines even though reconstruction already copied it into
    the first row label. It must not hide the standalone heading before it.
    A matching named total is still required by table_comparison_contexts.
    """
    lines = [_clean(line) for line in table.raw_header_lines if _clean(line)]
    for count in range(1, len(lines)):
        prefix = " ".join(lines[-count:])
        if first_label.casefold().startswith(prefix.casefold() + " "):
            return lines[-count - 1]
    return lines[-1] if lines else ""


def table_comparison_contexts(table: ExtractedTable) -> dict[int, tuple[str | None, str | None]]:
    """Map source row indexes to an evidenced (parent, table subject)."""
    headings = {_clean(line).casefold() for line in table.raw_body_lines}
    # The first group heading may be retained as the last header line instead
    # of a body row. It is a parent only if a matching named total bounds that
    # exact first group; a caption or familiar metric name is not enough.
    labels = [_clean(row.cells[0] or "") if row.cells else "" for row in table.rows]
    header_tail = _first_group_heading(table, labels[0] if labels else "")
    parents: dict[int, str] = {}
    previous_total = -1
    for end, label in enumerate(labels):
        subtotal = re.fullmatch(r"(?i)(?:sub\s*total|total)\s+(?:of\s+)?(.+)", label)
        if not subtotal:
            continue
        parent = _clean(subtotal.group(1))
        folded = parent.casefold()
        if folded in headings:
            starts = [index for index in range(previous_total + 1, end)
                      if labels[index].casefold() == folded
                      or labels[index].casefold().startswith(folded + " ")]
            if len(starts) == 1:
                for index in range(starts[0], end):
                    if table.rows[index].alignment_status == "resolved":
                        parents[index] = parent
        if previous_total == -1 and header_tail.casefold() == folded and end > 0:
            group = table.rows[:end]
            # A second heading, source-page boundary, or unresolved row breaks
            # the source-copy contract. Never propagate a header across it.
            if all(row.alignment_status == "resolved" and row.page == table.page
                   and any(cell and cell.strip() for cell in row.cells[1:])
                   for row in group):
                for index in range(end):
                    parents[index] = header_tail
        previous_total = end

    subject = _caption_subject(table)
    # A printed breakdown makes each component relative to its total. A
    # generic "summary of ..." does not qualify an otherwise complete measure.
    caption = " ".join([*table.raw_context_lines, *table.raw_header_lines])
    components = bool(_qualified_caption(table) or movement_subject(caption) or re.search(
        r"(?i)\btable\s+(?:sets?\s+forth|shows?|presents?|provides?)\s+(?:a\s+)?breakdown of\b",
        caption))
    return {
        index: (parents.get(index), subject if components or _contextual_label(label) else None)
        for index, label in enumerate(labels)
        if index in parents or (subject and (components or _contextual_label(label)))
    }


def with_comparison_context(
    observation: Observation,
    contexts: dict[int, tuple[str | None, str | None]],
) -> Observation:
    """Return an enriched copy; IDs, labels, numeric values and evidence stay intact."""
    parent, subject = contexts.get(observation.row_id, (None, None))
    dimensions = dict(observation.dimensions)
    updates: dict[str, object] = {}
    if parent and not observation.source_section:
        updates["parent_section"] = parent
        dimensions["section"] = parent
    if subject:
        dimensions["table_context"] = subject
    if dimensions != observation.dimensions:
        updates["dimensions"] = dimensions
    return observation.model_copy(update=updates) if updates else observation


def restore_comparison_context(
    observations: Iterable[Observation], tables: Iterable[ExtractedTable],
) -> list[Observation]:
    """Replay retained facts against their exact source cells, without re-extraction.

    Missing, ambiguous or changed source coordinates leave the observation alone.
    This permits older JSON exports to gain context while retaining all raw facts.
    """
    table_map = {table.table_id: table for table in tables}
    contexts = {key: table_comparison_contexts(table) for key, table in table_map.items()}
    result: list[Observation] = []
    for observation in observations:
        table = table_map.get(observation.effective_table_id or "")
        row, column = observation.row_id, observation.column_id
        if (table is not None and row is not None and column is not None
                and 0 <= row < len(table.rows) and 0 < column < len(table.rows[row].cells)
                and table.rows[row].alignment_status == "resolved"
                and table.rows[row].cells[column] == observation.raw_value
                and any(source.page == table.rows[row].page
                        and source.table_id == table.table_id
                        and source.row_label == table.rows[row].cells[0]
                        for source in observation.evidence)):
            observation = with_comparison_context(observation, contexts[table.table_id])
        result.append(observation)
    return result
