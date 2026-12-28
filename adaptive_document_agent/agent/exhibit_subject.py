"""Verify a numbered row name without adding its digits to the pool of source values."""
from collections import Counter
from dataclasses import replace
from decimal import Decimal
import re

from adaptive_document_agent.extraction.numeric_parser import parse_number
from adaptive_document_agent.services.calendar_claims import _MONTH_NUMBER
from adaptive_document_agent.services.claim_facts import BoundNarrative, NumberedSubject, Reference, Role, TableCell
from adaptive_document_agent.services.financial_formatter import currency_from_unit, normalize_currency_symbol
from adaptive_document_agent.services.qualification_terms import numeric_view
from adaptive_document_agent.services.source_amount_literal import source_amount_literal

from .exhibit_spans import cited_span


def _identifier(owner):
    """A single embedded identifier in a complete name. Standalone quantities stay visible."""
    name, anchor = owner.subject, owner.mention
    if (owner.role != Role.DECISION or not anchor or anchor.link != "name" or anchor.spelling != "exact"
            or owner.comparison or owner.subject_reference or owner.start or owner.end != len(owner.text)
            or not 0 <= anchor.start < anchor.end <= owner.end or anchor.text != name
            or owner.text[anchor.start:anchor.end] != name or owner.text.count(name) != 1
            or anchor.start and not owner.text[anchor.start-1].isspace()
            or anchor.end < owner.end and owner.text[anchor.end] not in " .?!,"):
        return False
    # The number belongs inside a hyphenated classifier followed by a lexical
    # head. Reject years, date ranges, currency/scale tokens and measured units.
    words = name.split(" ")
    numbered = [i for i, word in enumerate(words) if not word.isalpha()]
    if len(numbered) != 1 or numbered[0] == len(words)-1:
        return False
    index, = numbered
    prefix, _, digits = words[index].rpartition("-")
    return (len(prefix) >= 2 and prefix.isalpha() and bool(re.fullmatch(r"[0-9]{1,3}", digits))
            and prefix.casefold() not in _MONTH_NUMBER and not currency_from_unit(name)
            and not re.fullmatch(r"fy|year|quarter|month|week|day|period|cad|chf|cnh", prefix, re.I)
            and not any(c.isdecimal() for c in owner.text[:anchor.start] + owner.text[anchor.end:])
            and not re.fullmatch(r"percent(?:age)?|points?|bps?|pp|times|million|billion|thousand|trillion|"
                                 r"years?|quarters?|months?|weeks?|days?|hours?|minutes?|seconds?", words[index+1], re.I))


def _printed_row(subject, page, table, index):
    """Match the complete line including all columns. Only the name may wrap."""
    if (table.page != page.page_number or index is None or not 0 <= index < len(table.rows)
            or sum(bool(r.cells) and r.cells[0] == subject for r in table.rows) != 1):
        return
    row = table.rows[index]
    cells = row.cells
    if (row.page != table.page or row.is_section_header or row.alignment_status != "resolved"
            or not cells or not all(cells) or cells[0] != subject
            or any(len(field) != len(cells) for field in (table.headers, table.column_periods))
            or row.column_periods and (len(row.column_periods) != len(cells) or any(
                p and p != table.column_periods[i] for i, p in enumerate(row.column_periods)))
            or [r for r in table.raw_cells if r and r[0] == subject] != [cells]):
        return
    if page.raw_tables:
        originals = [t for t in page.raw_tables if t.table_id == table.table_id]
        if len(originals) != 1:
            return
        original, = originals
        if not original.rows:
            # Geometry extraction stores a literal grid separately from its
            # interpreted headers. Rebuild it from the audited raw snapshot.
            from adaptive_document_agent.extraction.source_table_audit import page_inventory_errors
            from adaptive_document_agent.extraction.table_extractor import TableExtractor
            if original.source_layout_status != "checked" or page_inventory_errors(page):
                return
            if TableExtractor()._analytical_copy(original) != table:
                return
        elif any(getattr(original, key) != getattr(table, key) for key in (
                "page", "rows", "raw_cells", "raw_body_lines", "headers", "column_periods",
                "column_types", "column_scales", "column_currencies")):
            return
    label = r"\s+".join(map(re.escape, subject.split()))
    values = r"[ \t]+".join(map(re.escape, cells[1:]))
    pattern = rf"^[ \t]*({label}[ \t]+{values})[ \t]*\r?$"
    matches = list(re.finditer(pattern, page.text, re.M))
    if len(matches) != 1:
        return
    match, = matches
    start, end = match.span(1)
    if table.raw_body_lines and sum(line.split() == match[1].splitlines()[-1].split()
                                    for line in table.raw_body_lines) != 1:
        return
    return Reference(table.page, start, end, match[1])


def _cell(obs, table, index):
    col = obs.column_id
    cells = table.rows[index].cells
    if (obs.table_id != table.table_id or obs.row_id != index or obs.metric_original != cells[0]
            or col is None or not 0 < col < len(cells) or obs.raw_value != cells[col]
            or not obs.period or table.column_periods[col] != obs.period
            or obs.validation_status != "valid" or obs.anomaly_notes or obs.fact_type != "reported_fact"
            or obs.value is None or obs.normalized_value not in (None, obs.value)
            or obs.currency and not source_amount_literal(obs)
            or any(field and len(field) != len(cells) for field in
                   (table.column_scales, table.column_currencies, table.column_types))
            or table.column_types and obs.dimensions.get("column_role") not in (None, table.column_types[col])
            or table.column_scales and table.column_scales[col] not in (None, obs.unit_scale)
            or table.column_currencies and table.column_currencies[col] and (
                normalize_currency_symbol(table.column_currencies[col]) != normalize_currency_symbol(obs.currency))
            or len(obs.evidence) != 1):
        return
    proof, = obs.evidence
    if not obs.currency:
        number = parse_number(obs.raw_value)
        if (not number or number.currency or number.scale != 1 or not obs.unit_scale
                or Decimal(str(number.value)) * Decimal(str(obs.unit_scale)) != Decimal(str(obs.value))):
            return
    if (proof.page == table.page and proof.table_id == table.table_id and proof.row_label == cells[0]
            and proof.column_label == table.headers[col] and proof.text == cells[col]
            and proof.extraction_method == "digital_table"):
        return TableCell(obs.id, col, obs.period, obs.raw_value, None, obs.value, obs.unit, obs.unit_scale, obs.currency)


def _primary_row(subject, primary, observations, pages):
    """Check every primary observation against the same physical printed row."""
    if not primary or not observations or any(
            key not in observations or observations[key].id != key for key in primary):
        return
    items = [observations[key] for key in primary]
    first = items[0]
    if not first.table_id or len(first.evidence) != 1:
        return
    candidates = [p for p in pages if p.page_number == first.evidence[0].page]
    if len(candidates) != 1:
        return
    page, = candidates
    tables = [t for t in page.tables if t.table_id == first.table_id]
    if len(tables) != 1:
        return
    table, = tables
    original = _printed_row(subject, page, table, first.row_id)
    if not original:
        return
    cells = [_cell(o, table, first.row_id) for o in items]
    if not all(cells) or len({c.column for c in cells}) != len(items):
        return
    proof = NumberedSubject(table.table_id, first.row_id, original, tuple(sorted(cells, key=lambda c: c.column)))
    return page, proof


def bind_numbered_subject(owner, primary, observations, pages):
    """No alias, companion-only row or quote from a different statement can supply a name."""
    if not _identifier(owner) or not (matched := _primary_row(owner.subject, primary, observations, pages)):
        return owner
    page, proof = matched
    row = proof.source
    for key, evidence in zip(owner.passage_ids, owner.evidence, strict=True):
        if evidence.page == row.page and evidence.start <= row.start < evidence.end:
            span = cited_span(owner, key, [page]).source
            if span.start <= row.start and row.end <= span.end:
                return replace(owner, numbered_subject=proof)
    return owner


_DURATION_ROW = re.compile(
    r"\d+(?:\.\d+)?\s*(?:to|[-–—]|至|到)\s*\d+(?:\.\d+)?\s*"
    r"(?:seconds?|minutes?|hours?|days?|weeks?|months?|quarters?|years?|秒|分钟|分鐘|小时|小時|天|日|周|週|[个個]?月|季度?|年)",
    re.I)


def duration_row_title(title, primary, observations, pages):
    """Only an entire, printed duration category can serve as this exhibit's heading."""
    from adaptive_document_agent.services.source_duration_conditions import duration_boundary
    if not title or not any(c.isdecimal() for c in title):
        return
    boundary = duration_boundary(title, 0)
    if not _DURATION_ROW.fullmatch(title) and not (boundary and boundary[0].end() == len(title)):
        return
    if _primary_row(title, primary, observations, pages):
        return title


def numbered_owner(bound):
    if isinstance(bound, BoundNarrative) and bound.statements and bound.statements[0].numbered_subject:
        decision, limitation = bound.statements
        if not _identifier(decision) or bound.text != decision.text + " " + limitation.text:
            raise ValueError("Stale numbered subject")
        # A caller retaining the cell proof must also retain the decision's
        # own references. Recheck every nonblank part at the original offsets.
        row = decision.numbered_subject.source
        if (row.end - row.start != len(row.text) or row.start < 0 or row.page < 1
                or len(decision.passage_ids) != len(decision.evidence)
                or not " ".join(row.text.split()).startswith(decision.subject + " ")):
            raise ValueError("Stale numbered source row")
        stop = row.start
        for ref in sorted(decision.evidence, key=lambda p: p.start):
            if ref.page != row.page or ref.end <= row.start or ref.start >= row.end:
                continue
            left, right = max(row.start, ref.start), min(row.end, ref.end)
            if (left < stop or row.text[stop-row.start:left-row.start].strip()
                    or ref.text[left-ref.start:right-ref.start] != row.text[left-row.start:right-row.start]):
                raise ValueError("Changed numbered row citation")
            stop = right
        if stop != row.end:
            raise ValueError("Missing numbered row citation")
        return decision


def title_view(title, bound, *, duration_title=None):
    owner = numbered_owner(bound)
    if (owner and title == owner.subject) or (duration_title and title == duration_title):
        return re.sub(r"\d", "x", title)
    return title


def decision_view(text, bound, rows):
    owner = numbered_owner(bound)
    if not owner:
        return text
    proof = owner.numbered_subject
    printed = Counter((c.period, c.raw, c.unit, c.scale, c.currency) for c in proof.cells)
    displayed = Counter((r.get("period"), r.get("raw"), r.get("unit"), r.get("scale"), r.get("currency")) for r in rows)
    if (owner.text != text or not printed or printed != displayed or any(
            row.get("metric") != owner.subject or row.get("pages") != [proof.source.page] for row in rows)):
        raise ValueError("Stale numbered subject or displayed cells")
    anchor = owner.mention
    return text[:anchor.start] + title_view(anchor.text, bound) + text[anchor.end:]


def check_numbered_page(page, insight, primary, context, result, observations):
    """Rebuild the complete original message, including all calculated captions, before publication."""
    from .chart_interpretation import _raw_rows
    from .chart_series_context import interim_comparison, selected_rate
    from .exhibit_restatements import bind_display_copy
    from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions

    bound = page._bound_narrative
    owner = numbered_owner(bound)
    current = bind_numbered_subject(replace(owner, numbered_subject=None), primary, observations, result.document.pages)
    if (current != owner or page.title != owner.subject or any(
            not any(q.page == p.page and p.text in q.text for q in page.context_evidence) for p in owner.evidence)):
        raise ValueError("Changed numbered subject, observation or cited row")
    companions, comparison = interim_comparison(result, primary, context["source_rows"])
    if set(companions) != set(page.companion_ids):
        raise ValueError("Changed comparison for a numbered subject")
    if companions:
        combined = bind_numbered_subject(replace(owner, numbered_subject=None), set(primary) | set(companions),
                                         observations, result.document.pages)
        if not combined.numbered_subject:
            raise ValueError("Unverified comparison cells for a numbered subject")
    rate = selected_rate(result, insight, primary)
    copy = bind_display_copy(dict(judgment=owner.text, qualification=bound.statements[1].text),
                             _raw_rows(result, primary), comparison, rate[1] if rate else "", narrative=bound)
    if copy.message(bound.text) != page.message:
        raise ValueError("Changed caption for a numbered subject")
    members = [observations[oid] for oid in set(primary) | set(companions)]
    expanded = tuple(expand_bound_flow_captions(c, members, result) for c in copy.captions)
    return replace(bound, numbered_captions=(copy.captions, expanded))


def verified_message_view(text, bound):
    """Only on an exact recompiled message or its verified reader rendering."""
    view = numeric_view(text, bound)
    owner = numbered_owner(bound)
    if not owner:
        return view
    if not bound.matches(text):
        raise ValueError("Stale numbered decision")
    mention = owner.mention
    label = title_view(mention.text, bound)
    # Check the entire generated suffix before masking a single occurrence
    # in each caption. Never search arbitrary authored prose for more names.
    body = view[:mention.start] + label + view[mention.end:len(bound.text)]
    for captions in bound.numbered_captions or ((),):
        if text == " ".join((bound.text, *captions)):
            return " ".join((body, *(c.replace(owner.subject, label, 1) for c in captions)))
    raise ValueError("Unverified numbered subject caption")
