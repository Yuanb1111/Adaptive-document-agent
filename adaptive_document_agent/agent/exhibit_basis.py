"""A source explanation of reported amounts is not evidence of a change between them."""
import re
from typing import Literal

from pydantic import Field

from adaptive_document_agent.services.claim_facts import Role
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.relation_spans import keys, occurrences

from .change_evidence import _cut
from .chart_operating_timing import _CAUSE, _DIRECTION
from .exhibit_causality import _statements, locate
from .exhibit_continuation import COUNTERWEIGHTS, _adjacent
from .exhibit_level_evidence import checked_level, printed_levels
from .exhibit_periods import _column, mentions
from .exhibit_physical_row import verify_source_cell
from .exhibit_series import _list_subject
from .exhibit_single import _single_witness, original_series_table


class SeriesBasis(StrictStructuredOutput):
    """Explain a complete paired list without retyping or selecting individual amounts."""
    kind: Literal["series_basis"]
    source_link: str = Field(min_length=1, max_length=100, description=(
        "Only the literal link immediately following the paired list ending in respectively. "
        "A sentence explaining a fluctuation cannot support this relationship."
    ))
    reason: str = Field(min_length=1, max_length=580)
    anchor: str = Field(min_length=1, max_length=180)


def _list(proof, relation):
    """The complete, originally punctuated list must immediately precede the declared basis."""
    reason = locate(proof, relation.reason)
    statements = _statements(proof)
    statement = next((s for s in statements if s.start <= reason.start and reason.end <= s.end), None)
    if not statement:
        raise ValueError("The explanation must belong to one source statement")
    following = next(statements, None)
    if (following and _adjacent(proof, statement, following)
            and COUNTERWEIGHTS.intersection(keys(following.text))):
        raise ValueError("An adjoining offset prevents an unqualified series explanation")
    link = locate(statement, relation.source_link)
    anchor = locate(reason, relation.anchor)
    prefix = statement.text[:link.start-statement.start]
    boundary = re.search(r"\brespectively\s*,\s*$", prefix, re.I)
    if (not boundary or not _CAUSE.fullmatch(" ".join(link.text.casefold().split()))
            or not statement.text[link.end-statement.start:reason.start-statement.start].isspace()
            or statement.text[reason.end-statement.start:] not in {".", "。"}
            or re.search(r"\n\s*\n", statement.text) or _DIRECTION.search(statement.text)
            or set(keys(statement.text)) & (COUNTERWEIGHTS | {"except", "excluding", "without", "neither", "but"})
            or any(c.isdigit() for c in reason.text) or not any(c.isalpha() for c in anchor.text)
            or keys(reason.text[:anchor.start-reason.start]) not in {(), ("the",), ("a",), ("an",)}):
        raise ValueError("A series basis needs one literal, unqualified explanation of the reported levels")
    return _cut(statement, 0, boundary.start()+len("respectively"))


def verify_basis(driver, proof, coordinates, observations, pages):
    """Match all reported groups to their displayed columns, never compare unlike periods."""
    source = _list(proof, driver.relation)
    periods = mentions(source)
    amounts = printed_levels(source, [p.source for p in periods])
    name = keys(driver.subject)
    if (not periods or not amounts or keys(source.text[:periods[0].source.start-source.start])
            not in {(), ("for",), ("for", "the")}):
        raise ValueError("The basis requires a complete calendar-first disclosure")
    _list_subject(source, name, amounts, periods, grouped=True)
    selected = {}
    for scope, facts in coordinates.items():
        for fact in facts:
            if fact.role != Role.OBSERVATION:
                continue
            oid, = fact.rows
            row = observations.get(oid)
            if not row or keys(row.metric_original) != name:
                continue
            if oid != row.id or scope != row.period or scope in selected:
                raise ValueError("Ambiguous or detached displayed period for the reported basis")
            selected[scope] = row
    labels = [p.label for p in periods]
    if len(set(labels)) != len(labels) or set(labels) != selected.keys():
        raise ValueError("The complete reported series must match the displayed periods")
    rows = [selected[label] for label in labels]
    first = rows[0]
    table = original_series_table(first, observations, pages)
    if [r.column_id for r in rows] != [i for i, kind in enumerate(table.column_types) if kind == "amount"]:
        raise ValueError("The reported series must retain the physical amount column order")
    # Preserve signed cells. An unsigned amount can describe the magnitude
    # of a consistently parenthesized series, never a direction or delta.
    magnitude = all(r.raw_value and r.raw_value.startswith("(") and r.raw_value.endswith(")")
                    and r.value is not None and r.value < 0 for r in rows)
    for period, amount, row in zip(periods, amounts, rows, strict=True):
        if (not period.closing or row.value is None or row.unit != "currency" or not row.currency
                or not row.raw_unit or row.dimensions.get("column_role") != "amount"
                or row.table_id != first.table_id or row.row_id != first.row_id
                or row.entity != first.entity or row.category_dimensions != first.category_dimensions
                or (row.unit_scale, row.currency, row.raw_unit) != (first.unit_scale, first.currency, first.raw_unit)
                or _single_witness(row, observations, pages) != table):
            raise ValueError("The basis must refer to one originally measured series")
        _column(row, period, pages)
        verify_source_cell(row, pages, full_table=True)
        checked_level(amount, row, magnitude)


def verify_basis_copy(driver, copy):
    """The reader claim can give only the declared subject and its qualitative basis."""
    name, term = keys(driver.subject), keys(driver.relation.anchor)
    body = keys(copy.body)
    if (copy.link != "name" or keys(copy.mention) != name or not name or not term
            or len(list(occurrences(copy.body, name))) != 1
            or body[:2] not in {("reports", "that"), ("states", "that"), ("notes", "that")}
            or body[2:2+len(name)] != name
            or body[2+len(name):] not in {(verb, *term, ".") for verb in ("reflect", "reflects")}):
        raise ValueError("The wording must preserve the reported basis without claiming a comparative movement")
