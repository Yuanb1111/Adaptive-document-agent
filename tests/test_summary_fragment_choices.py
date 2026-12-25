"""Full-block partitions, identifier integrity and excerpt isolation."""
from copy import deepcopy
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.summary_protocol import (
    SummaryReadBatch, TextBatch, compile_ranges, fragment_ref, schema_for, source_payload,
)
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_summary_evidence_ranges import FUTURE, WRAPPED, fixture


def route(native):
    return SimpleNamespace(replays_responses=False, supports_strict_schema=lambda stage: native)


def partition():
    _, blocks, raw = fixture('North\nSouth\nEast\nWest\n')
    b, = blocks
    other = b.model_copy(update=dict(id='other', page=2, text='甲\n乙\n丙'))
    template = dict(raw['parts'][0], last_ref='before_next', facts=[])
    rows = [dict(template, block_id=block.id, first_ref=fragment_ref(block, n))
            for block, n in [(b, 1), (b, 3), (b, 4), (other, 1), (other, 2)]]
    return [b, other], dict(parts=rows)


def test_issued_choices_are_shared_by_both_routes_and_do_not_contain_source_text():
    blocks, raw = partition()
    native, text = [schema_for(route(option), blocks) for option in (True, False)]
    assert native.__name__ == text.__name__ == 'SummaryReadBatch'
    wire = native.wire_schema()
    assert wire == text.model_json_schema()
    assert 'North' not in str(wire) and '甲' not in str(wire)
    assert wire['$defs']['SummaryFragment']['enum'] == [
        ref for b in source_payload(blocks) for ref, _ in b['fragments']]
    assert all(s.model_validate(raw).model_dump() == raw for s in (native, text))
    assert inspect_schema(wire).enum_values == inspect_schema(SummaryReadBatch.wire_schema()).enum_values + 9


@pytest.mark.parametrize('native', [True, False])
@pytest.mark.parametrize('oversized', [True, False])
def test_complete_multiblock_reads_have_only_one_boundary_per_part(native, oversized):
    blocks, raw = partition()
    if oversized:
        blocks[-1].text += '\nmore' * 1100
    schema = schema_for(route(native), blocks, starts_only=True)
    inspect_schema(schema.model_json_schema()).require_capacity()
    response = schema.model_validate(raw)
    audit = {}
    located = compile_ranges(response, blocks, whole_batch_audit=audit)
    assert located.parts[2].end_line == 4
    assert located.parts[-1].end_line == len(blocks[-1].text.splitlines())
    assert len(audit['partition_ranges']) == len(raw['parts'])
    raw['parts'][0]['last_ref'] = raw['parts'][1]['first_ref']
    with pytest.raises(ValidationError):
        schema.model_validate(raw)
    # A conflicting original submission still fails when read from an archive.
    with pytest.raises(ValueError, match='conflicts'):
        compile_ranges(SummaryReadBatch.model_validate(raw), blocks, whole_batch_audit={})


@pytest.mark.parametrize('native', [True, False])
@pytest.mark.parametrize('key', ['first_ref', 'last_ref', 'block_id'])
def test_near_matches_are_never_accepted(key, native):
    blocks, raw = partition()
    schema = schema_for(route(native), blocks)
    row = raw['parts'][0]
    token = row['first_ref' if key == 'last_ref' else key]
    row[key] = token[:-1] + ('a' if token[-1] != 'a' else 'b')
    with pytest.raises(ValidationError):
        schema.model_validate(raw)
    with pytest.raises(ValueError):
        compile_ranges(SummaryReadBatch.model_validate(raw), blocks, whole_batch_audit={})


@pytest.mark.parametrize('native', [True, False])
def test_complete_read_preserves_real_submitted_start_and_binds_the_verbatim_quote(native):
    result, blocks, raw = fixture()
    last = raw['parts'][0]['last_ref']
    raw['parts'][0]['last_ref'] = 'before_next'
    gateway = strict_gateway(deepcopy(raw))
    with (patch.object(LLMGateway, 'replays_responses', False),
          patch.object(gateway, 'supports_strict_schema', return_value=native)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert not outcome.error and len(gateway.client.calls) == 1
    attempt, = outcome.audit['attempts']
    assert attempt['submitted'] == raw
    proof, = attempt['partition_ranges']
    assert proof == dict(block_id=blocks[0].id, page=1, part_index=0,
                         first_ref=raw['parts'][0]['first_ref'], last_ref=last,
                         start_line=1, end_line=len(WRAPPED.splitlines()))
    fact = outcome.parts[0].facts[0]
    assert fact.value_evidence.scope.text == WRAPPED
    assert fact.value_evidence.evidence == FUTURE


@pytest.mark.parametrize('explicit', [False, True])
def test_exclusive_boundaries_restart_at_each_full_block(explicit):
    blocks, raw = partition()
    if explicit:
        raw['parts'][1]['last_ref'] = fragment_ref(blocks[0], 3)
    submitted = schema_for(route(True), blocks).model_validate(raw)
    audit = {}
    located = compile_ranges(submitted, blocks, whole_batch_audit=audit)
    assert [(p.start_line, p.end_line) for p in located.parts] == [(1, 2), (3, 3), (4, 4), (1, 1), (2, 3)]
    assert len(audit['partition_ranges']) == 5 - explicit
    assert submitted.model_dump() == raw


@pytest.mark.parametrize('error', ['skipped_first', 'overlap', 'gap', 'repeat', 'reverse', 'foreign',
                                   'absent', 'interleaved', 'block_order', 'skipped_first_second_block'])
def test_incomplete_or_ambiguous_partitions_fail_closed(error):
    blocks, raw = partition()
    rows = raw['parts']
    if error == 'skipped_first':
        rows.pop(0)
    elif error == 'skipped_first_second_block':
        rows.pop(3)
    elif error == 'overlap':
        rows[0]['last_ref'] = rows[1]['first_ref']
    elif error == 'gap':
        rows[0]['last_ref'] = rows[0]['first_ref']
    elif error == 'repeat':
        rows[2]['first_ref'] = rows[1]['first_ref']
    elif error == 'reverse':
        rows[1], rows[2] = rows[2], rows[1]
    elif error == 'foreign':
        rows[1]['first_ref'] = rows[-1]['first_ref']
    elif error == 'absent':
        del rows[3:]
    elif error == 'interleaved':
        rows[2], rows[3] = rows[3], rows[2]
    elif error == 'block_order':
        rows[:] = rows[3:] + rows[:3]
    valid_shape = schema_for(route(True), blocks).model_validate(raw)
    with pytest.raises(ValueError):
        compile_ranges(valid_shape, blocks, whole_batch_audit={})


def test_an_incomplete_quotation_cannot_reach_through_the_next_start():
    _, blocks, raw = fixture()
    row = raw['parts'][0]
    row['last_ref'] = 'before_next'
    raw['parts'].append(dict(row, first_ref=fragment_ref(blocks[0], 5), facts=[]))
    with pytest.raises(ValueError):
        compile_ranges(SummaryReadBatch.model_validate(raw), blocks, whole_batch_audit={})


@pytest.mark.parametrize('native', [True, False])
def test_excerpt_does_not_expose_choices_or_acquire_its_neighbours(native):
    blocks, raw = partition()
    base = SummaryReadBatch if native else TextBatch
    assert schema_for(route(native)) is base
    with pytest.raises(ValueError, match='explicit endpoints'):
        compile_ranges(base.model_validate(raw), blocks)


@pytest.mark.parametrize('size', [1, 410, 999, 1001])
def test_choice_capacity_keeps_all_fragments_or_uses_exact_local_checks(size):
    _, blocks, raw = fixture('x\n' * size)
    schema = schema_for(route(True), blocks)
    inspect_schema(schema.wire_schema()).require_capacity()
    assert (schema is SummaryReadBatch) == (size >= 999)
    raw['parts'][0].update(facts=[], last_ref='before_next')
    located = compile_ranges(schema.model_validate(raw), blocks, whole_batch_audit={})
    assert located.parts[0].end_line == size
    raw['parts'][0]['first_ref'] = 'unknown'
    with pytest.raises(ValueError):
        compile_ranges(schema.model_validate(raw), blocks, whole_batch_audit={})
