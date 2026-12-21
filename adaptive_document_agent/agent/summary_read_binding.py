"""Bind model reading to literal lines and reconcile only mechanical layout."""
from collections import Counter

from adaptive_document_agent.models.summary import SummaryFact, SummaryPart
from adaptive_document_agent.services.summary_reference import reader_identified_reference, standalone_reference
from adaptive_document_agent.services.summary_ranges import locate_range
from adaptive_document_agent.services.summary_validation import fact_errors
from adaptive_document_agent.services.summary_value_binding import compile_values
from adaptive_document_agent.utils.ids import stable_id
from .summary_literal_evidence import (
    literal_facts, preserve_terminal_page_marker, quarantine_annotation, terminal_layout_endpoint,
)


def bind_reading(response, blocks, result, record, *, literal_fallback=False, repair_owned_ranges=False,
                 full_reread=False):
    if literal_fallback:
        from .summary_span_ownership import reconcile_contained_spans, quarantine_empty_terminal_layout
        response = reconcile_contained_spans(response, blocks, record)
        response = quarantine_empty_terminal_layout(response, blocks, record)
    by_id = {b.id: b for b in blocks}
    parts, errors = [], []
    for part in response.parts:
        block = by_id.get(part.block_id)
        if block is None:
            errors.append('Summary reader cites an unknown source block')
            continue
        if literal_fallback:
            part = terminal_layout_endpoint(part, block, record)
            part = quarantine_annotation(part, block, record)
        lines = block.text.splitlines(keepends=True)
        source = ''.join(lines[part.start_line-1:part.end_line])
        owned = 1 <= part.start_line <= part.end_line <= len(lines)
        # A bridge remains substantive for downstream editorial coverage. A
        # source-proved pointer retains its line ownership without a slide fact.
        bridge = part.role == 'transition'
        pointer = (owned and not part.facts and reader_identified_reference(part)
                   and standalone_reference(source))
        if bridge or pointer:
            role = 'content' if bridge else 'reference'
            record.setdefault('source_roles', []).append(dict(
                block_id=block.id, page=block.page, start_line=part.start_line, end_line=part.end_line,
                original_role=part.role, role=role))
            part = part.model_copy(update={'role': role})
        # A full reread can mislabel the printed footer just as a targeted
        # repair can. Require the same literal page-end and line proof in both.
        if full_reread or repair_owned_ranges:
            part = preserve_terminal_page_marker(part, block, lines, source, result, record)
        facts = []
        retain_full_passage = False
        # After semantic repartitioning has been attempted, a still-crossing
        # quote cannot substantiate a claim. Keep the entire assigned passage
        # for the editor instead; never borrow the neighbouring part's evidence.
        crossing = [f for f in part.facts if not part.start_line <= f.quote_start_line <= f.quote_end_line <= part.end_line]
        if (repair_owned_ranges and part.role == 'content' and crossing
                and 1 <= part.start_line <= part.end_line <= len(lines)
                and all(1 <= f.quote_start_line <= f.quote_end_line <= len(lines) for f in part.facts)
                and len(source.strip()) >= 8):
            record.setdefault('quarantined_cross_part_facts', []).append({
                'block_id': block.id, 'start_line': part.start_line, 'end_line': part.end_line,
                'facts': [f.model_dump() for f in part.facts]})
            facts = literal_facts(source, block.page)
            part = part.model_copy(update={'facts': []})
        for fact in part.facts:
            if not part.start_line <= fact.quote_start_line <= fact.quote_end_line <= part.end_line <= len(lines):
                errors.append('Summary fact source span is outside its assigned part')
                continue
            try:
                quote = (locate_range(source, fact.evidence).text if fact.evidence is not None
                         else ''.join(lines[fact.quote_start_line-1:fact.quote_end_line]).strip())
                if literal_fallback and part.role == 'content' and 0 < len(quote) < 8:
                    # Quarantine the claim. Keep the complete owned passage,
                    # even when the passage itself is only a short source label.
                    record.setdefault('short_literal_quotes', []).append(dict(
                        block_id=block.id, start_line=fact.quote_start_line, end_line=fact.quote_end_line,
                        model_fact=fact.model_dump()))
                    retain_full_passage = True
                    continue
                if len(quote) > 6000:
                    # The page fits the request but its exact quote need not fit
                    # one fact. Preserve all words; discard no source or qualifiers.
                    facts.extend(literal_facts(quote, block.page))
                    record.setdefault('long_literal_quotes', []).append({
                        'block_id': block.id, 'start_line': fact.quote_start_line,
                        'end_line': fact.quote_end_line, 'model_fact': fact.model_dump()})
                    continue
                bound = SummaryFact(label=fact.label, text=fact.text,
                    source_quote=quote,
                    source_pages=[block.page])
                failures = []
                if fact.evidence is not None or fact.value_links or fact.text != quote:
                    try:
                        bound = compile_values(bound, result, source, block_id=block.id, page=block.page,
                            first=part.start_line, start=fact.quote_start_line, end=fact.quote_end_line,
                            links=fact.value_links, evidence=fact.evidence)
                        if bound.value_evidence and not fact.value_links and 'value_links' in fact.model_fields_set:
                            raise ValueError('Measured text cannot declare an empty value list')
                    except ValueError as exc:
                        failures.append(str(exc))
                        if not literal_fallback:
                            errors.extend(failures)
                if literal_fallback:
                    failures.extend(fact_errors(bound, result, source, block.page, literal_reading=True))
                if failures and literal_fallback:
                    # This is internal evidence capture, never published slide copy.
                    record.setdefault('literal_extracts', []).append({
                        'block_id': block.id, 'start_line': fact.quote_start_line,
                        'end_line': fact.quote_end_line, 'rejected_paraphrase': fact.text,
                        'errors': failures})
                    retain_full_passage = True
                    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
                    if PresentationPlanValidator._numbers(bound.label) - PresentationPlanValidator._numbers(source):
                        record['literal_extracts'][-1]['rejected_label'] = bound.label
                else:
                    facts.append(bound)
            except ValueError as exc:
                errors.append('Invalid Summary fact source span: ' + str(exc))
        if retain_full_passage and 1 <= part.start_line <= part.end_line <= len(lines):
            # A rejected paraphrase can have omitted a header or qualification.
            # Give the editor the whole owned passage, not only the narrow quote.
            facts = literal_facts(source, block.page)
        if (owned and part.role == 'content' and not part.facts and not facts and source.strip()
                and (bridge or (len(source.strip()) >= 8
                                and (literal_fallback or 'facts' in part.model_fields_set)))):
            # The model has classified and assigned this passage, but cannot
            # safely paraphrase it (e.g. a table lead-in). Retain literal internal
            # evidence, not an invented claim. The editor must still author copy.
            facts = literal_facts(source, block.page)
            record.setdefault('literal_passages', []).append({'block_id': block.id, 'page': block.page,
                'start_line': part.start_line, 'end_line': part.end_line,
                'reason': 'Model-assigned content has no safe paraphrase; retained literal evidence for editing.'})
        parts.append(SummaryPart(**part.model_dump(exclude={'facts'}), facts=facts,
            bound_fact_indices=tuple(i for i, f in enumerate(facts) if f.value_evidence),
            id=stable_id('summary_part', block.id, part.start_line, part.end_line),
            source_page=block.page, source_text=source))
    return parts, errors


def line_coverage(parts, blocks):
    """Report exact source gaps and overlaps without interpreting their meaning."""
    details = []
    for block in blocks:
        lines = block.text.splitlines(keepends=True)
        counts = _counts(parts, block.id, len(lines))
        details.append({'block_id': block.id, 'page': block.page,
            'missing_lines': [i for i in range(1, len(lines)+1) if not counts[i]],
            'overlap_lines': [i for i in range(1, len(lines)+1) if counts[i] > 1],
            'outside_lines': sorted({i for p in parts if p.block_id == block.id
                                    for i in (p.start_line, p.end_line) if not 1 <= i <= len(lines)})})
    return details


def reconcile_layout(parts, blocks, record, *, targeted=False):
    """Keep substantive spans intact; account for whitespace and redundant layout.

    Nonblank missing lines are never inferred to be headings or page numbers.
    A partial layout duplicate may leave only blank lines to reassign, and
    every nonblank line must have a substantive owner. Raw responses stay
    in the enclosing audit.
    """
    parts = list(parts)
    changes = []
    for block in blocks:
        lines = block.text.splitlines(keepends=True)
        counts = _counts(parts, block.id, len(lines))
        substantive = {i for p in parts if p.block_id == block.id and p.role != 'layout'
                       and 1 <= p.start_line <= p.end_line <= len(lines)
                       for i in range(p.start_line, p.end_line+1)}
        retained = []
        for part in parts:
            if (part.block_id == block.id and part.role != 'layout' and not part.facts
                    and 1 <= part.start_line <= part.end_line <= len(lines)
                    and part.source_text == ''.join(lines[part.start_line-1:part.end_line])
                    and not part.source_text.strip()):
                # Whitespace has no semantic claim to extract. Keep its exact
                # ownership and raw text without asking the model to invent a
                # supporting fact. Nonblank passages and facts never enter here.
                changes.append({'action': 'classify_blank_lines', 'part_id': part.id,
                    'block_id': block.id, 'start_line': part.start_line, 'end_line': part.end_line,
                    'original_role': part.role, 'original_title': part.title,
                    'original_reading_note': part.reading_note})
                part = part.model_copy(update={'role': 'layout', 'title': 'Blank layout',
                    'reading_note': 'Only whitespace occurs in these literal source lines.'})
            if (part.block_id == block.id and part.role == 'layout' and not part.facts
                    and 1 <= part.start_line <= part.end_line <= len(lines)):
                span = range(part.start_line, part.end_line+1)
                nonblank = {i for i in span if lines[i-1].strip()}
                if not targeted and all(counts[i] > 1 for i in span):
                    action = 'remove_redundant_layout'
                elif (nonblank and nonblank <= substantive
                      and any(counts[i] == 1 for i in span)
                      and part.source_text == ''.join(lines[part.start_line-1:part.end_line])):
                    action = 'remove_overlapping_layout_padding'
                else:
                    retained.append(part)
                    continue
                counts.subtract(span)
                changes.append({'action': action, 'part_id': part.id, 'block_id': block.id,
                                'start_line': part.start_line, 'end_line': part.end_line})
                continue
            retained.append(part)
        parts = retained
        cursor = 1
        while cursor <= len(lines):
            if counts[cursor] or lines[cursor-1].strip():
                cursor += 1
                continue
            start = cursor
            while cursor <= len(lines) and not counts[cursor] and not lines[cursor-1].strip():
                cursor += 1
            end = cursor-1
            # A blank inside one unread passage belongs to the same pending
            # read. Assigning it now would split paragraphs and table headers.
            if start > 1 and cursor <= len(lines) and not counts[start-1] and not counts[cursor]:
                continue
            parts.append(SummaryPart(id=stable_id('summary_part', block.id, start, end),
                block_id=block.id, start_line=start, end_line=end, source_page=block.page,
                source_text=''.join(lines[start-1:end]), title='Blank layout', role='layout',
                reading_note='Only whitespace occurs in these literal source lines.'))
            changes.append({'action': 'assign_blank_lines', 'block_id': block.id,
                            'start_line': start, 'end_line': end})
    if changes:
        record['layout_reconciliation'] = changes
    return parts


def reconcile_terminal_markers(parts, blocks, result, record):
    """After targeted reading, retain only independently proved missing footers."""
    from adaptive_document_agent.services.summary_layout_evidence import layout_line_evidence
    pages = {page.page_number: page.text for page in result.document.pages}
    by_id = {block.id: block for block in blocks}
    additions = []
    for gap in missing_ranges(line_coverage(parts, blocks)):
        block = by_id[gap['block_id']]
        lines = block.text.splitlines(keepends=True)
        index = gap['start_line']
        if index != gap['end_line']:
            continue
        line = lines[index-1]
        text = pages.get(block.page, '')
        pos = block.char_start + sum(map(len, lines[:index-1]))
        if not line.strip() or text[pos:pos+len(line)] != line or text[pos+len(line):].strip():
            continue
        proof = layout_line_evidence(line, block.page, result)
        if len(proof) != 1 or proof[0].get('basis') != 'literal_terminal_page_marker':
            continue
        additions.append(SummaryPart(id=stable_id('summary_part', block.id, index, index),
            block_id=block.id, start_line=index, end_line=index, source_page=block.page,
            source_text=line, title='Page marker', role='layout',
            reading_note='The last visible line is the literal printed page marker.'))
        record.setdefault('unassigned_terminal_markers', []).append({**gap, 'proof': proof[0]})
    return [*parts, *additions]


def _counts(parts, block_id, length):
    # Invalid model endpoints remain validation errors, but cannot allocate a
    # counter proportional to an arbitrarily large out-of-source line number.
    return Counter(i for p in parts if p.block_id == block_id
                   for i in range(max(1, p.start_line), min(length, p.end_line)+1))


def missing_ranges(coverage):
    ranges = []
    if any(row['overlap_lines'] or row['outside_lines'] for row in coverage):
        return []
    for row in coverage:
        for number in row['missing_lines']:
            if ranges and ranges[-1]['block_id'] == row['block_id'] and ranges[-1]['end_line'] == number-1:
                ranges[-1]['end_line'] = number
            else:
                ranges.append({'block_id': row['block_id'], 'start_line': number, 'end_line': number})
    return ranges
