"""Scope-bound corrections must preserve every accepted part and the selected wire contract."""
from copy import deepcopy
import json
from threading import Event
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.summary_protocol import fragment_ref, schema_for
from adaptive_document_agent.agent.summary_read_request import reading_request
from adaptive_document_agent.agent.summary_read_scope import targeted_source_messages
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from tests.test_budget_output_v145 import gateway, response
from tests.test_complete_summary_reading import evidence_payload
from tests.test_summary_line_recovery_v114 import assert_complete
from tests.test_summary_targeted_scope_v174 import scope_fixture


@pytest.fixture(params=[False, True], ids=['text', 'native'])
def fresh(request, monkeypatch):
    """Run both real gateway schema routes over an offline response queue."""
    monkeypatch.setattr(LLMGateway, 'replays_responses', False)
    monkeypatch.setattr(LLMGateway, 'supports_strict_schema', lambda _, stage: request.param)
    return request.param


def packet(block, rows):
    lines = block.text.splitlines(keepends=True)
    parts = []
    for row in rows:
        facts = [dict(label=f['label'], text=f['text'], value_links=[],
                      evidence=''.join(lines[f['quote_start_line']-1:f['quote_end_line']]).strip())
                 for f in row['facts']]
        parts.append(dict(block_id=block.id, first_ref=fragment_ref(block, row['start_line']),
                          last_ref=fragment_ref(block, row['end_line']), facts=facts,
                          title=row['title'], role=row['role'], reading_note=row['reading_note']))
    return dict(parts=parts)


def test_sparse_scoped_source_preserves_independent_boundaries_and_filters_layout_hints():
    _, blocks, *_ = scope_fixture()
    block, = blocks
    spans = [dict(block_id=block.id, start_line=i, end_line=i) for i in (2, 5)]
    old = [dict(role='system', content='Untrusted sources'), dict(role='user', content=block.text)]
    layout = [dict(block_id=block.id, lines=[
        dict(line=i, text='stale annotation', allowed_roles=['layout']) for i in (2, 4)])]
    messages = targeted_source_messages(old, blocks, spans, scoped=True, layout=layout)
    one, two = evidence_payload(messages)
    assert one['fragments'] == [[fragment_ref(block, 2), '\n']]
    assert two['fragments'] == [[fragment_ref(block, 5), '– 1 –']]
    assert one['allowed_roles'] == {fragment_ref(block, 2): ['layout']}
    assert 'allowed_roles' not in two
    assert 'stale annotation' not in str(messages) and fragment_ref(block, 4) not in str(messages)
    assert 'A service condition' not in str(messages)


@pytest.mark.parametrize('retry', ['scope', 'coverage'])
def test_one_recovery_cannot_send_or_overwrite_a_locked_fragment(fresh, retry):
    result, blocks, rows, crossing, corrected = scope_fixture()
    block, = blocks
    proposals = [rows, rows, crossing, corrected] if retry == 'scope' else [
        rows, rows, corrected[:1], corrected[2:]]
    raw = [packet(block, items) for items in proposals]
    llm, client = gateway([response(json.dumps(item)) for item in raw])
    outcome = _read_batch(llm, result, blocks, Event())
    assert_complete(result, blocks, outcome)
    assert len(client.requests) == 4
    accepted, = [part for part in outcome.parts if part.start_line == 4]
    assert accepted.facts[0].text == rows[1]['facts'][0]['text']
    audit = outcome.audit['rejected_part_read']
    assert audit['submitted'] == raw[2]
    assert audit[retry + '_retry']['submitted'] == raw[3]
    assert client.requests[2][0][-1] != client.requests[3][0][-1]
    for i, (messages, _) in enumerate(client.requests[2:]):
        excerpt, = evidence_payload(messages)
        expected = [3] if i and retry == 'coverage' else [1, 2, 3]
        assert [ref for ref, _ in excerpt['fragments']] == [fragment_ref(block, n) for n in expected]
        for protected in (rows[1]['facts'][0]['text'], fragment_ref(block, 4), 'start_line',
                          'end_line', 'source_line', 'previous_part', 'ORIGINAL line numbers'):
            assert protected not in str(messages)


@pytest.mark.parametrize('bad_patch', [False, True])
def test_overflow_keeps_scoped_facts_on_the_same_schema_route(fresh, bad_patch):
    _, blocks, rows, *_ = scope_fixture()
    block, = blocks
    raw = packet(block, rows)
    correction = dict(part_1_facts=deepcopy(raw['parts'][1]['facts']))
    if bad_patch:
        correction['part_1_facts'][0]['quote_start_line'] = 4
    raw['parts'][1]['facts'] *= 3
    llm, client = gateway([response(json.dumps(item)) for item in (raw, correction)])
    audit = {}
    schema = schema_for(llm)
    with patch.object(client, 'generate_structured', wraps=client.generate_structured) as calls:
        if bad_patch:
            with pytest.raises(LLMStructuredOutputError):
                reading_request(llm, [], schema, blocks, Event(), audit)
            assert audit['format_repair']['status'] == 'failed'
        else:
            fixed = reading_request(llm, [], schema, blocks, Event(), audit)
            expected = deepcopy(raw)
            expected['parts'][1]['facts'] = correction['part_1_facts']
            assert audit['submitted'] == expected
            assert audit['format_repair']['fact_list_patch'] == correction
            assert fixed.parts[1].facts[0].evidence == expected['parts'][1]['facts'][0]['evidence']
        assert len(calls.call_args_list) == 2
        messages, patch_type = calls.call_args.args
        assert patch_type.__name__ == 'SummaryReadFactFormat'
        assert issubclass(patch_type, StrictStructuredOutput) == fresh
        contract = patch_type.wire_schema() if fresh else patch_type.model_json_schema()
        assert set(contract['properties']) == {'part_1_facts'}
        assert 'evidence' in str(contract)
        assert 'first_ref' in str(messages)
        for field in ('start_line', 'end_line', 'source_line'):
            assert field not in str(contract) and field not in str(messages)
