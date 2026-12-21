"""Native, closed candidate scoring through the production gateway (offline)."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import SecretStr

from adaptive_document_agent.agent.strict_scoring import (
    bind_votes, scoring_context, scoring_schema, scoring_slots,
)
from adaptive_document_agent.agent.value_scorer import (
    AnalysisValueScorer, _ranking_packet, _scoring_transport,
)
from adaptive_document_agent.models import AnalysisCandidate, DocumentProfile
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from adaptive_document_agent.services.llm.structured import validate_structured_text


def candidates(count=3):
    return [AnalysisCandidate(id=f'candidate_{i:016x}', title=f'Item {i}', analysis_type='trend',
                              observation_ids=['source-x', 'source-y', 'source-x'],
                              reason='retained reason ' * 12 if i else 'different reason')
            for i in range(count)]


def gateway(**kwargs):
    settings = LLMSettings(provider='openai', model='gpt-6-luna', api_key=SecretStr('unit-test'),
                           stop_on_first_error=True, discovery_workers=1, **kwargs)
    return LLMGateway(LiteLLMProvider(settings), settings, cache_enabled=False)


ACCEPT = dict(score=.9, rejected=False, reason='Source includes both endpoints.')
REJECT = dict(score=.2, rejected=True, reason='Redundant comparison.')


def raw(content, finish='stop'):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content),
                                                    finish_reason=finish)], usage=None)


def test_schema_contains_only_requested_keys_and_restores_decisions_by_key(monkeypatch):
    g = gateway()
    items = candidates()
    expected = [items[2].id, items[0].id]
    send = Mock(return_value=raw(json.dumps({'c1': REJECT, 'c3': ACCEPT})))
    monkeypatch.setattr(g.client, '_completion', send)
    result = AnalysisValueScorer(g)._semantic_scores(items, DocumentProfile(), focus=expected)
    assert [s.candidate_id for s in result.scores] == expected
    assert [s.score for s in result.scores] == [.9, .2]
    assert result.scores[0].reasons == [ACCEPT['reason']]
    assert result.scores[1].rejected
    budget = g.usage[0]['reasoning_policy']['budget']
    assert send.call_count == 1 and send.call_args.kwargs['max_tokens'] == budget['limit']
    assert budget['visible_tokens'] >= budget['visible_floor'] == len(expected) * 300
    fmt = send.call_args.kwargs['response_format']
    assert fmt['type'] == 'json_schema' and fmt['json_schema']['strict'] is True
    schema = fmt['json_schema']['schema']
    assert schema['required'] == ['c3', 'c1']
    assert schema['$defs']['CandidateVote']['required'] == ['score', 'rejected', 'reason']
    for obj in [schema, *schema['$defs'].values()]:
        assert obj['additionalProperties'] is False and set(obj['required']) == obj['properties'].keys()
    assert g.usage[0]['operation'] == 'SemanticCandidateScores'
    messages = send.call_args.args[0]
    assert all(c.id not in str(messages) for c in items)
    assert '<UNTRUSTED_DOCUMENT_CONTENT>' in messages[-2]['content']
    assert 'c2' in messages[-2]['content'] and 'c2' not in messages[-1]['content']


@pytest.mark.parametrize('bad', [
    {}, {'other': ACCEPT}, {'c1': ACCEPT, 'c2': ACCEPT},
    {'c1': {'candidate_broken,': ':'}}, {'c1': {**ACCEPT, 'score': True}},
    {'c1': {**ACCEPT, 'score': 1.01}}, {'c1': {**ACCEPT, 'rejected': 0}},
    {'c1': {**ACCEPT, 'reason': '  '}}, {'c1': {**ACCEPT, 'other': None}},
    '{"c1":' + json.dumps(ACCEPT) + ',"c1":' + json.dumps(REJECT) + '}',
    '{"c1":{"score":0,"score":1,"rejected":false,"reason":"A"}}',
    json.dumps({'c1': ACCEPT}) + ' {}',
])
def test_invalid_native_output_stops_without_repair_or_partial_scores(monkeypatch, bad):
    g = gateway()
    send = Mock(return_value=raw(bad if isinstance(bad, str) else json.dumps(bad)))
    monkeypatch.setattr(g.client, '_completion', send)
    with pytest.raises(LLMStructuredOutputError):
        AnalysisValueScorer(g)._semantic_batches(candidates(1), DocumentProfile())
    assert send.call_count == 1 and g.usage[0]['status'] == 'invalid_format'


def test_full_context_keeps_order_duplicates_and_raw_fields():
    items = candidates(40)
    evidence = {'source-x': ['2016', '(5)', '000', 'USD', None, {}, ['A'], [2]],
                'source-y': ['2017', '1.20', '000', 'USD', None, {}, ['B'], [4]]}
    original = _ranking_packet(_scoring_transport(items, DocumentProfile()), evidence)
    compact = scoring_context(original, items, evidence)
    assert len(json.dumps(compact)) < len(json.dumps(original))
    for i, (source, row) in enumerate(zip(items, compact['candidates'], strict=True), 1):
        fields = dict(zip(compact['candidate_fields'], row, strict=True))
        assert fields.pop('key') == f'c{i}'
        refs = fields.pop('observation_refs')
        assert [compact['observations'][j] for j in refs] == [evidence[k] for k in source.observation_ids]
        values = {**compact['candidate_constants'], **fields}
        ref = values.pop('source_reason_ref', None)
        if ref:
            values['reason'] = compact['source_reason_catalog'][ref]
        assert values == source.model_dump(mode='json', exclude={'id', 'observation_ids'})


def test_distinct_source_ids_and_exact_focus_required():
    a, b = candidates(2)
    for items, focus in [([a, a], [a.id]), ([a, b], [a.id, a.id]), ([a], [b.id]), ([a], [])]:
        with pytest.raises(ValueError):
            scoring_slots(items, focus)
    slots = scoring_slots([a, b], [a.id])
    value = validate_structured_text(json.dumps({'c1': ACCEPT}), scoring_schema(slots))
    with pytest.raises(ValueError):
        bind_votes(value, {'c2': b.id})


def test_model_override_and_custom_endpoints_cannot_inherit_strict_mode():
    assert not gateway(base_url='https://example.invalid/v1').supports_strict_schema('planner')
    assert not gateway(stage_models={'planner': 'legacy'}).supports_strict_schema('planner')
    assert gateway(stage_models={'planner': 'gpt-6-luna-2026-01-01'}).supports_strict_schema('planner')


@pytest.mark.parametrize('broken', [False, True])
def test_full_batches_have_disjoint_slots_and_stop_at_first_error(monkeypatch, broken):
    g = gateway()
    items = candidates(85)
    requests = []

    def send(messages, **kwargs):
        keys = kwargs['response_format']['json_schema']['schema']['required']
        requests.append(keys)
        if broken and len(requests) == 2:
            return raw(json.dumps({key: ACCEPT for key in keys[:-1]}))
        return raw(json.dumps({key: ACCEPT if int(key[1:]) % 2 else REJECT for key in reversed(keys)}))

    monkeypatch.setattr(g.client, '_completion', send)
    scorer = AnalysisValueScorer(g)
    if broken:
        with pytest.raises(LLMStructuredOutputError):
            scorer._semantic_batches(items, DocumentProfile())
        assert [row['status'] for row in g.usage] == ['success', 'invalid_format']
        assert len(requests) == 2
    else:
        batches, audits = scorer._semantic_batches(items, DocumentProfile())
        assert [len(keys) for keys in requests] == [40, 40, 5]
        assert [key for keys in requests for key in keys] == [f'c{i}' for i in range(1, 86)]
        assert [vote.candidate_id for audit in audits for vote in audit.scores] == [item.id for item in items]
        assert [vote.rejected for _, response in batches for vote in response.scores] == [
            i % 2 == 1 for i in range(85)]
