"""Semantic ranges on the wire, physical positions inside the reading pipeline."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from adaptive_document_agent.models.summary import SummaryOperand, SummaryRole
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.summary_ranges import line_bounds, locate_range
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
    role: SummaryRole | Literal['transition']
    reading_note: str = Field(min_length=1, max_length=6000)
    facts: list[ScopedFact] = Field(max_length=2)


class SummaryReadBatch(StrictStructuredOutput):
    parts: list[ScopedPart] = Field(min_length=1, max_length=256)


# Both routes must advertise and accept precisely the same data. Keep the
# existing operation name for the gateway's token policy, metrics and logs.
TextBatch = create_model('SummaryReadBatch', __config__=ConfigDict(extra='forbid', strict=True),
                         parts=(list[ScopedPart], Field(min_length=1, max_length=256)))


def uses_scopes(gateway):
    return getattr(gateway, 'replays_responses', None) is False


def schema_for(gateway):
    if not uses_scopes(gateway):
        from .summary_reader import SummaryReadBatch as ArchivedBatch
        return ArchivedBatch
    return SummaryReadBatch if gateway.supports_strict_schema('presentation') else TextBatch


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
            excerpts.append(dict(block_id=block.id, page=block.page, fragments=fragments))
    return excerpts


def compile_ranges(response, blocks):
    """Derive coordinates only after locating the entire passage within its owner."""
    from .summary_reader import ReadFact, ReadPart, SummaryReadBatch as LocatedBatch
    index = {}
    for block in blocks:
        lines = block.text.splitlines(keepends=True)
        refs = {fragment_ref(block, i): i for i in range(1, len(lines)+1)}
        if len(refs) != len(lines) or block.id in index:
            raise ValueError('Ambiguous summary fragment identity')
        index[block.id] = refs, lines
    parts = []
    for part in response.parts:
        if part.block_id not in index:
            raise ValueError('Unknown summary block')
        refs, lines = index[part.block_id]
        first, last = refs.get(part.first_ref), refs.get(part.last_ref)
        if first is None or last is None or first > last:
            raise ValueError('Missing or reversed summary fragment boundaries')
        source = ''.join(lines[first-1:last])
        facts = []
        for fact in part.facts:
            scope = locate_range(source, fact.evidence)
            start, end = line_bounds(source, first, scope)
            facts.append(ReadFact(**fact.model_dump(), quote_start_line=start, quote_end_line=end))
        parts.append(ReadPart(**part.model_dump(exclude={'facts', 'first_ref', 'last_ref'}),
                              start_line=first, end_line=last, facts=facts))
    return LocatedBatch(parts=parts)
