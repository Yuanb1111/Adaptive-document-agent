"""Bind a fully quoted noun phrase to a single, independently witnessed measure."""
import re

from adaptive_document_agent.extraction.normalizer import infer_unit_defaults
from adaptive_document_agent.services.decision_units import _UNITS
from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol
from adaptive_document_agent.services.relation_spans import keys, occurrences, original
from adaptive_document_agent.services.source_amount_literal import source_amount_literal

from .change_evidence import _cut
from .exhibit_causality import _statements, require_fact_start
from .exhibit_continuation import _adjacent, _resumed_offset
from .exhibit_graph import validate_graph
from .exhibit_level_evidence import bind_single_level
from .exhibit_physical_row import verify_source_cell


_ITEM = r"\((?:[0-9]+|[a-z]|[ivxlcdm]+)\)"
_LINK = re.compile(
    r"(?:(?:primarily|mainly|largely|principally) )?"
    r"(?:due to|because of|because|attributable to|driven by|resulting from|owing to|explained by)"
    rf"(?: {_ITEM})?", re.I)


def _direct_reasons(causal, proof, plan, *, measured):
    """A shared link or a literal list marker must cover each complete direct reason."""
    event, link = causal.event, causal.link
    statements = _statements(proof)
    statement = next((s for s in statements if s.start <= event.start < s.end), None)
    if (not statement or causal.excerpt.end < statement.end
            or not event.end <= link.start < link.end < statement.end
            or proof.text[event.end-proof.start:link.start-proof.start].strip() not in {"", ","}
            or not _LINK.fullmatch(" ".join(link.text.split()))):
        raise ValueError("The dated change needs its own complete, direct attribution")
    following = next(statements, None)
    if following and _adjacent(proof, statement, following) and _resumed_offset(following, plan):
        raise ValueError("A separate offset cannot be omitted from a single-period explanation")
    cursor = link.end
    for branch in sorted(causal.graph.branches, key=lambda b: b.reason.start):
        reason = branch.reason
        gap = proof.text[cursor-proof.start:reason.start-proof.start]
        # A relative clause can share the preceding reason's literal link.
        relative = (measured and cursor > link.end and branch.link == link
                    and re.fullmatch(r"\s*,\s+(?:to|for|of|with|in|on)\s+", gap, re.I)
                    and re.match(r"(?:which|whom)\b", reason.text, re.I))
        if (branch.parent or branch.role != "contributes" or reason.start < cursor or reason.end > statement.end
                or not relative and not re.fullmatch(rf"\s*[,;]?\s*(?:and\s+)?(?:{_ITEM}\s*)?", gap, re.I)
                or branch.link != link and not cursor <= branch.link.start < branch.link.end <= reason.start):
            raise ValueError("Each listed cause must retain its own source position and role")
        cursor = reason.end
    # The final verbatim reason may itself include the statement's full stop.
    tail = proof.text[cursor-proof.start:statement.end-proof.start].strip()
    if not statement.text.endswith((".", "。")) or (cursor != statement.end and tail not in {".", "。"}):
        raise ValueError("Incomplete source sentence for the dated change")


def _single_witness(row, observations, pages):
    unit = infer_unit_defaults(row.raw_unit or "")
    if (not row.table_id or row.row_id is None or row.row_id < 0 or not row.column_id
            or row.validation_status != "valid" or row.anomaly_notes or row.fact_type != "reported_fact"
            or row.normalized_value not in (None, row.value) or row.normalized_unit not in (None, row.unit)
            or unit.unit and unit.unit != row.unit or unit.scale and unit.scale != row.unit_scale
            or unit.currency and normalize_currency_symbol(unit.currency) != normalize_currency_symbol(row.currency)
            or (row.currency or row.unit == "currency") and not source_amount_literal(row)
            or len(row.evidence) != 1):
        raise ValueError("Missing verified observation for the single-period change")
    witness, = row.evidence
    tables = [t for p in pages if p.page_number == witness.page
              for t in getattr(p, "tables", ()) if t.table_id == row.table_id]
    if (len(tables) != 1 or witness.table_id != row.table_id or witness.text != row.raw_value
            or witness.extraction_method != "digital_table"
            or keys(witness.row_label or "") != keys(row.metric_original)
            or not 0 < row.column_id < len(tables[0].headers)
            or witness.column_label != tables[0].headers[row.column_id]):
        raise ValueError("A single-period subject needs its own physical cell witness")
    for other in observations.values():
        if (other.id != row.id and other.table_id == row.table_id and other.row_id == row.row_id
                and (other.column_id == row.column_id or other.metric_original == row.metric_original
                     and (other.entity != row.entity or other.category_dimensions != row.category_dimensions))):
            raise ValueError("Ambiguous owner or duplicate observation for the single-period cell")
    return tables[0]


def original_series_table(row, observations, pages):
    """Require both extraction snapshots and the full table on the original page, including wrapped labels."""
    table = _single_witness(row, observations, pages)
    page, = [p for p in pages if p.page_number == row.evidence[0].page]
    raw, = [t for t in getattr(page, "raw_tables", ()) if t.table_id == table.table_id]
    if not table.raw_cells or raw != table:
        raise ValueError("Missing the original series table and header")
    return table


def _single_cell(row, observations, pages, *, wrapped=False):
    table = _single_witness(row, observations, pages)
    if wrapped and (not table.raw_cells or table.column_periods.count(row.period) != 1
                    or table.default_currency or table.default_unit not in (None, row.unit)
                    or table.default_unit_scale not in (None, 1)
                    or table.default_raw_unit and table.default_raw_unit.casefold() not in _UNITS[row.unit]):
        raise ValueError("Missing or conflicting source units or period for the printed level")
    verify_source_cell(row, pages, wrapped=wrapped)


def _measured_period(causal, proof, period, observations, pages, display, declared, *, further):
    """A quoted closing amount must be the only material between 'to' and its date link."""
    event, marker = causal.event, causal.marker
    row = observations[period.endpoint.observation]
    if (not proof.page or declared[:1] not in {("our",), ("the",)} or len(declared) != len(display) + 1
            or row.unit not in _UNITS or row.unit_family != row.unit or row.dimensions.get("column_role") != "amount"
            or row.as_of_date or row.period_start or len(row.evidence) != 1 or row.evidence[0].page != proof.page):
        raise ValueError("A measured disclosure requires a local, unit-bearing table observation")
    if further:
        from .exhibit_progression import verify_progression
        previous = verify_progression(causal, proof, period, row, observations, pages, display, declared)
        for cell in (previous, row):
            _single_witness(cell, observations, pages)
    else:
        _single_cell(row, observations, pages, wrapped=True)
    period = bind_single_level(period, causal, observations)
    amount, date = period.endpoint.source_amount, period.endpoint.source_period
    if (not amount or keys(event.text[marker.end-event.start:amount.start-event.start]) != ("to",)
            or keys(event.text[amount.end-event.start:date.start-event.start])
            not in {("in",), ("in", "the"), ("for",), ("for", "the")}):
        raise ValueError("A single closing level must lead directly to its own reporting period")
    if declared[1:] != display:
        from .exhibit_measure_identity import verify_inflected_measure
        verify_inflected_measure(causal, proof, row, observations, pages, display, declared)
    return period


def verify_single_disclosure(causal, proof, plan, period, observations, pages):
    """Check the complete event before comparing a determiner-free display label."""
    event, name, marker = causal.event, causal.subject, causal.marker
    display = keys(plan.display_subject)
    row = observations[period.endpoint.observation]
    date = period.endpoint.source_period
    declared = keys(causal.explicit_subject or "")
    require_fact_start(proof, event)
    gap = event.text[name.end-event.start:marker.start-event.start]
    further = bool(re.fullmatch(r"\s+further\s+", gap, re.I))
    if (causal.graph.origin != "declared" or not display or keys(row.metric_original) != display
            or keys(name.text) != declared or name.start < event.start
            or [original(event, hit) for hit in occurrences(event.text, declared)] != [name]
            or not event.start < name.end < marker.start < marker.end < date.start < date.end == event.end
            or not (gap.isspace() or further)
            or marker.text.casefold() not in {"increased", "decreased", "rose", "fell", "grew", "declined"}):
        raise ValueError("Expected the exact measure, direction and date in one unqualified event")
    between = keys(event.text[marker.end-event.start:date.start-event.start])
    measured = between[:1] == ("to",)
    if further and (not measured or name.start != event.start or declared[1:] != display):
        raise ValueError("A further change needs the full repeated name and an explicit closing level")
    if name.start != event.start:
        # Some declarations quote the noun phrase without its article. Only
        # the event itself can witness the missing prefix, never nearby prose.
        prefix = event.text[:name.start-event.start]
        if (not measured or prefix.rstrip().casefold() not in {"our", "the"} or not prefix[-1].isspace()
                or len(declared) != len(display)):
            raise ValueError("Expected the full source name at the start of the measured event")
        name = _cut(event, 0, name.end-event.start)
        declared = keys(name.text)
        validate_graph(causal.graph, causal.excerpt, causal.anchor, name)
    if measured:
        period = _measured_period(causal, proof, period, observations, pages, display, declared, further=further)
    elif (declared not in (display, ("our", *display), ("the", *display))
          or between not in {("in",), ("during",), ("for",), ("for", "the")}):
        raise ValueError("Expected the exact measure, direction and date in one unqualified event")
    else:
        _single_cell(row, observations, pages)
    _direct_reasons(causal, proof, plan, measured=measured)
    # A signed cause cannot repeat either spelling of the root.
    label = declared[1:] if measured else display
    labels = list(occurrences(name.text, label))
    if len(labels) != 1 or labels[0].end != len(name.text):
        raise ValueError("The displayed label must be the complete source measure")
    validate_graph(causal.graph, causal.excerpt, causal.anchor, original(name, labels[0]))
    if label != display and any(b.measure and keys(b.measure.text) == display for b in causal.graph.branches):
        raise ValueError("Repeated measure in a causal chain")
    return period
