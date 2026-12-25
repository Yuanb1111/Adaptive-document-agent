"""Semantic ranges on the wire, physical positions inside the reading pipeline."""
from collections import Counter
from itertools import groupby
from typing import Literal

from pydantic import ConfigDict, Field, create_model
from typing_extensions import TypeAliasType

from adaptive_document_agent.models.summary import SummaryOperand, SummaryRole
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.summary_ranges import line_bounds, locate_range
from adaptive_document_agent.services.summary_reference import reference_windows
from adaptive_document_agent.utils.ids import stable_id


class ScopedFact(StrictStructuredOutput):
    label: str = Field(min_length=1, max_length=6000)
    text: str = Field(min_length=1, max_length=6000)
    evidence: str = Field(min_length=8, max_length=6000)
    value_links: list[SummaryOperand]


class ScopedPart(StrictStructuredOutput):
    block_id: str
    first_ref: str
    last_ref: str
    title: str = Field(min_length=1, max_length=6000)
    role: SummaryRole | Literal['transition'] = Field(description=(
        "Use content for warnings, advice, conditions, explanations, or multiple directions, "
        "even when they cite another section. Use reference only for one bare pointer. "
        "If uncertain, choose content with facts=[] for review of the entire passage."))
    reading_note: str = Field(min_length=1, max_length=6000)
    facts: list[ScopedFact] = Field(max_length=2, description=(
        "Use [] to retain a complete source passage for separate editorial interpretation. "
        "Prefer this for tables, lists, forecasts, or several values or periods. Optional "
        "short claims require their own evidence and one link for each measurement."))


class SummaryReadBatch(StrictStructuredOutput):
    parts: list[ScopedPart] = Field(min_length=1, max_length=256)


# Both routes must advertise and accept precisely the same data. Keep the
# existing operation name for the gateway's token policy, metrics and logs.
TextBatch = create_model('SummaryReadBatch', __config__=ConfigDict(extra='forbid', strict=True),
                         parts=(list[ScopedPart], Field(min_length=1, max_length=256)))


def uses_scopes(gateway):
    return getattr(gateway, 'replays_responses', None) is False


def schema_for(gateway, blocks=None, *, starts_only=False):
    if not uses_scopes(gateway):
        from .summary_reader import SummaryReadBatch as ArchivedBatch
        return ArchivedBatch
    base = SummaryReadBatch if gateway.supports_strict_schema('presentation') else TextBatch
    if not blocks:
        return base
    # Multiple complete blocks have independent ends. Keep each start a
    # model decision and derive its exclusive boundary inside the same block.
    # An oversized enum must not re-enable a second, conflicting boundary.
    fallback = base
    if starts_only:
        start = create_model('ScopedPart', __base__=ScopedPart,
                             last_ref=(Literal['before_next'], ...))
        fallback = create_model('SummaryReadBatch', __base__=base,
                                parts=(list[start], Field(min_length=1, max_length=256)))
    ids = tuple(b.id for b in blocks)
    count = sum(len(b.text.splitlines(keepends=True)) for b in blocks)
    if not count or count > 1000:
        return fallback
    refs = tuple(fragment_ref(b, n) for b in blocks
                 for n in range(1, len(b.text.splitlines(keepends=True))+1))
    ref = TypeAliasType('SummaryFragment', Literal[refs])
    fields = {}
    if not any(next(reference_windows(b.text.splitlines()), None) for b in blocks):
        # No source range in this request can earn a navigation exemption.
        # The editor still sees prose with citations and all its qualifications.
        fields['role'] = (Literal['content', 'heading', 'layout', 'transition'], ...)
    end = Literal['before_next'] if starts_only else ref | Literal['before_next']
    part = create_model('ScopedPart', __base__=ScopedPart, block_id=(Literal[ids], ...),
                        first_ref=(ref, ...), last_ref=(end, ...), **fields)
    schema = create_model('SummaryReadBatch', __base__=base,
                          parts=(list[part], Field(min_length=1, max_length=256)))
    # Large blocks still undergo the identical local ownership checks.
    return fallback if inspect_schema(schema.model_json_schema()).needs_compact_choices else schema


def fragment_ref(block, line):
    return 's' + stable_id('fragment', block.id, line).rsplit('_', 1)[-1][:10]


def source_payload(blocks, ranges=None):
    """Use locally issued endpoints. Independent excerpts never share writable scope."""
    excerpts = []
    for block in blocks:
        lines = block.text.splitlines(keepends=True)
        groups = ([(1, len(lines))] if ranges is None else
                  [(r['start_line'], r['end_line']) for r in ranges if r['block_id'] == block.id])
        for first, last in groups:
            if not 1 <= first <= last <= len(lines):
                raise ValueError('Invalid writable summary scope')
            fragments = [(fragment_ref(block, n), lines[n-1]) for n in range(first, last+1)]
            excerpt = dict(block_id=block.id, page=block.page, fragments=fragments)
            if ranges is None:
                pointers = [[fragments[a-1][0], fragments[b-1][0]] for a, b in reference_windows(lines)]
                if pointers:
                    excerpt['bare_pointers'] = pointers
            excerpts.append(excerpt)
    return excerpts


def _attested_continuations(resolved, by_id, audit):
    """Bind a wrapped quotation that fully supplies an otherwise unowned gap.

    Only a full read exposes both neighbours and all competing owners. A
    targeted excerpt cannot establish that a neighbouring fragment is free.
    No line is reassigned and no new quote is made from a partial match.
    """
    owners = Counter((part.block_id, n) for part, first, last in resolved
                     for n in range(first, last+1))
    ends = {}
    for i, ((part, first, last), (following, boundary, _)) in enumerate(zip(resolved, resolved[1:])):
        bid = part.block_id
        if (part.role != 'content' or not part.facts or bid != following.block_id
                or last + 1 >= boundary or owners[bid, boundary] != 1
                or any(owners[bid, n] != 1 for n in range(first, last+1))
                or any(owners[bid, n] for n in range(last+1, boundary))):
            continue
        block, _, lines = by_id[bid]
        continuation = lines[last-1:boundary-1]
        if (any(not line.strip() for line in continuation)
                or any(line.rstrip().endswith(tuple('.!?;:。！？；：')) for line in continuation[:-1])):
            continue
        for fact in part.facts:
            try:
                quote = locate_range(block.text, fact.evidence)
            except ValueError:
                continue
            start, end = line_bounds(block.text, 1, quote)
            if not first <= start <= last or end != boundary-1:
                continue
            # The entire gap, including the last qualification, must be in
            # the literal evidence. Never absorb even a suffix on that line.
            if not quote.text.endswith(continuation[-1].rstrip()):
                continue
            ends[i] = end
            audit.setdefault('quoted_continuations', []).append(dict(
                block_id=bid, page=block.page, part_index=i, original_last_ref=part.last_ref,
                start_line=first, original_end_line=last, end_line=end,
                block_quote=quote.model_dump()))
            break
    return ends


def _terminal_starts(parts, index, audit, result):
    """A duplicate start may describe body and a separate, mechanically provable folio."""
    from adaptive_document_agent.services.summary_layout_evidence import terminal_page_marker
    scoped = list(parts)
    for i in range(1, len(parts)):
        body, tail = parts[i-1:i+1]
        if (tail.role != 'layout' or tail.facts or body.role != 'content'
                or tail.block_id != body.block_id or body.first_ref != tail.first_ref
                or body.last_ref != 'before_next' or tail.last_ref != 'before_next'
                or (i+1 < len(parts) and parts[i+1].block_id == tail.block_id)):
            continue
        block, refs, lines = index[tail.block_id]
        first = refs.get(body.first_ref)
        match = terminal_page_marker(block, lines, result)
        if not first or not match:
            continue
        marker, proof = match
        if first >= marker or not any(line.strip() for line in lines[first-1:marker-1]):
            continue
        start = fragment_ref(block, marker)
        scoped[i] = tail.model_copy(update={'first_ref': start})
        audit.setdefault('terminal_layout_starts', []).append(dict(
            part_index=i, block_id=block.id, page=block.page, submitted_ref=tail.first_ref,
            first_ref=start, marker_line=marker, proof=proof))
    return scoped


def _partition_ranges(parts, index, audit, result):
    """Resolve explicitly selected half-open ranges only within a full block."""
    by_start = {p.block_id for p in parts if p.last_ref == 'before_next'}
    if by_start:
        if audit is None:
            raise ValueError('A partial summary read requires explicit endpoints')
        order = [key for key, _ in groupby(parts, key=lambda p: p.block_id)]
        if order != list(index):
            raise ValueError('Summary partition needs every block in source order')
        if result is not None:
            parts = _terminal_starts(parts, index, audit, result)
    resolved, proof = [], []
    for i, part in enumerate(parts):
        if part.block_id not in index:
            raise ValueError('Unknown summary block')
        block, refs, lines = index[part.block_id]
        first, last = refs.get(part.first_ref), refs.get(part.last_ref)
        if part.block_id in by_start:
            previous = parts[i-1] if i else None
            following = parts[i+1] if i+1 < len(parts) else None
            if (previous is None or previous.block_id != part.block_id) and first != 1:
                raise ValueError('Summary partition must start at the first fragment of its block')
            end = len(lines)
            if following and following.block_id == part.block_id:
                boundary = refs.get(following.first_ref)
                if boundary is None:
                    raise ValueError('Missing summary partition boundary')
                end = boundary - 1
            if part.last_ref == 'before_next':
                last = end
                proof.append(dict(block_id=block.id, page=block.page, part_index=i,
                                  first_ref=part.first_ref, last_ref=fragment_ref(block, end),
                                  start_line=first, end_line=end))
            elif last != end:
                raise ValueError('Explicit endpoint conflicts with the summary partition')
        if first is None or last is None or first > last:
            raise ValueError('Missing or reversed summary fragment boundaries')
        resolved.append((part, first, last))
    if proof:
        audit['partition_ranges'] = proof
    return resolved


def compile_ranges(response, blocks, *, whole_batch_audit=None, result=None):
    """Derive coordinates only after locating the entire passage within its owner."""
    from .summary_reader import ReadFact, ReadPart, SummaryReadBatch as LocatedBatch
    index = {}
    for block in blocks:
        lines = block.text.splitlines(keepends=True)
        refs = {fragment_ref(block, i): i for i in range(1, len(lines)+1)}
        if len(refs) != len(lines) or block.id in index:
            raise ValueError('Ambiguous summary fragment identity')
        index[block.id] = block, refs, lines
    resolved = _partition_ranges(response.parts, index, whole_batch_audit, result)
    ends = {}
    if whole_batch_audit is not None:
        ends = _attested_continuations(resolved, index, whole_batch_audit)
    parts = []
    for i, (part, first, last) in enumerate(resolved):
        last = ends.get(i, last)
        source = ''.join(index[part.block_id][2][first-1:last])
        facts = []
        for fact in part.facts:
            scope = locate_range(source, fact.evidence)
            start, end = line_bounds(source, first, scope)
            facts.append(ReadFact(**fact.model_dump(), quote_start_line=start, quote_end_line=end))
        parts.append(ReadPart(**part.model_dump(exclude={'facts', 'first_ref', 'last_ref'}),
                              start_line=first, end_line=last, facts=facts))
    return LocatedBatch(parts=parts)
