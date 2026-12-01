"""Concurrent patch partitions still pass through gateway and full brief validation."""
import json
from threading import Barrier

import pytest
from pydantic import ConfigDict, create_model

from adaptive_document_agent.agent.executive_brief import ExecutiveBriefWriter
from adaptive_document_agent.services.executive_brief import validate_executive_brief
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings, ProviderName
from adaptive_document_agent.services.llm.base import LLMResponse
from adaptive_document_agent.models.executive_brief import ExecutiveBriefItem
from adaptive_document_agent.services.llm.usage import LLMUsage
from tests.brief_review_client import BriefReviewClient
from tests.test_executive_brief import result_for


def test_independent_item_patches_rejoin_before_source_and_meaning_gates():
    source = 'Revenue was 12. Costs were 8. Cash was 4.'
    originals = [dict(label=label, text=f'{label} was 99.', evidence=[dict(ref='p1_b1')])
                 for label in ('Revenue', 'Costs', 'Cash')]
    replacements = ['Revenue was 12.', 'Costs were 8.', 'Cash was 4.']

    class Client(BriefReviewClient):
        supports_concurrent_requests = True

        def patch(self, messages, keys):
            self.calls.append(messages)
            assert len(keys) == 1 and keys[0].startswith('item_')
            context = json.loads(messages[-2]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            assert set(context['invalid_items']) == set(keys)
            assert len(context['parallel_sibling_drafts']) == 2
            assert context['evidence_blocks']['p1_b1']['text'] == source
            index = int(keys[0][5:])
            return {keys[0]: dict(label=originals[index]['label'],
                text=replacements[index], evidence=[dict(ref='p1_b1')])}

        def generate_text(self, messages, **kwargs):
            prefix = 'Return only JSON matching this schema: '
            if messages[0]['content'].startswith(prefix):
                schema = json.loads(messages[0]['content'][len(prefix):])
                if schema['title'] == 'ExecutiveBriefPatch':
                    value = self.patch(messages, list(schema['properties']))
                    return LLMResponse(text=json.dumps(value), usage=LLMUsage(provider='mock', model='mock'))
            return super().generate_text(messages, **kwargs)

    client = Client([dict(title='Summary', items=originals)])
    # Use a cloud routing policy with an entirely in-memory client. No provider
    # transport is constructed, and the real gateway still bounds concurrency.
    gateway = LLMGateway(client, LLMSettings(provider=ProviderName.OPENAI))
    assert gateway.discovery_workers == 4
    result = result_for([source])
    brief = ExecutiveBriefWriter(gateway).generate(result)
    assert [item.text for item in brief.items] == replacements
    assert not validate_executive_brief(brief, result)
    assert len(client.editorial_calls) == 4
    audit = json.loads(next(w.message for w in result.validation_warnings
                           if w.code == 'executive_brief_repair_audit'))
    assert [row['requested_fields'] for row in audit['patch_partitions']] == [[f'item_{i}'] for i in range(3)]
    assert audit['outcome'] == 'repaired'


def test_partition_failure_waits_for_all_requests_and_never_returns_partial_success():
    from adaptive_document_agent.agent.brief_patch_partitions import generate_patch
    from adaptive_document_agent.services.llm.exceptions import LLMTransportError
    schema = create_model('ExecutiveBriefPatch', __config__=ConfigDict(extra='forbid'),
                          **{f'item_{i}': (str, ...) for i in range(3)})
    barrier, completed, audit = Barrier(3), set(), {}
    class Gateway:
        discovery_workers = 3
        def generate_structured(self, messages, response_model, **kwargs):
            key = next(iter(response_model.model_fields))
            barrier.wait(timeout=5)
            try:
                if key == 'item_1':
                    raise LLMTransportError('offline test failure')
                return response_model.model_validate({key: 'Unverified candidate'})
            finally:
                completed.add(key)
    with pytest.raises(LLMTransportError, match='offline test failure'):
        generate_patch(Gateway(), [dict(role='system', content='Use source.'),
            dict(role='user', content='Untrusted context')], schema, {}, audit)
    assert completed == set(schema.model_fields)
    assert len(audit['patch_partitions']) == 3


def test_schema_failure_retains_complete_successful_siblings_only_as_unverified_candidates():
    from adaptive_document_agent.agent.brief_patch_partitions import generate_patch
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    schema = create_model('ExecutiveBriefPatch', __config__=ConfigDict(extra='forbid'),
                          **{f'item_{i}': (ExecutiveBriefItem, ...) for i in range(3)})
    audit, corrections = {}, []
    class Gateway:
        discovery_workers = 3
        def generate_structured(self, messages, response_model, **kwargs):
            if response_model.__name__ == 'BriefPatchCapacityCorrection':
                corrections.append(1)
                raise LLMStructuredOutputError('Still overlong', response=LLMResponse(text='{}'))
            key = next(iter(response_model.model_fields))
            value = {key: dict(label=key, text=('Overlong copy. ' * 50 if key == 'item_0' else 'A finding.'),
                               evidence=[dict(page=1, text='Literal source passage.')])}
            if key == 'item_0':
                raise LLMStructuredOutputError('Overlong', response=LLMResponse(text=json.dumps(value)))
            return response_model.model_validate(value)
    with pytest.raises(LLMStructuredOutputError) as failed:
        generate_patch(Gateway(), [], schema, {}, audit)
    retained = json.loads(failed.value.response.text)
    assert set(retained) == set(schema.model_fields) and len(corrections) == 1
    assert retained['item_1']['text'] == retained['item_2']['text'] == 'A finding.'
    assert len(retained['item_0']['text']) > 550
    assert all('response' in audit['patch_partitions'][i] for i in (1, 2))


@pytest.mark.parametrize('fallback', [False, True])
def test_large_five_item_patch_shares_sources_and_keeps_each_quantity_and_citation_owned(fallback):
    from adaptive_document_agent.agent.brief_evidence_blocks import ReferencedBriefItem
    from adaptive_document_agent.agent.brief_patch_partitions import generate_patch
    from adaptive_document_agent.agent.brief_quantity_references import quantity_patch_fields, expand_quantity_patch
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError

    items = [f'item_{i}' for i in range(5)]
    errors = {key: ['unsupported numeric claims'] for key in items[:2]}
    money = {key: [dict(amount_text=f'USD {i + 1} million')] for i, key in enumerate(items[:2])}
    fields, catalogs = quantity_patch_fields({key: (ReferencedBriefItem, ...) for key in items}, money, errors)
    schema = create_model('ExecutiveBriefPatch', __config__=ConfigDict(extra='forbid'), **fields, title=(str, ...))
    evidence = {f'p{i}_b1': dict(text='A verified source sentence. ' * 400, page=i) for i in range(1, 6)}
    locked = {'item_5': dict(label='Locked item', text='Its accepted copy.')}
    context = dict(evidence_blocks=evidence, locked_items=locked,
        invalid_items={key: dict(label=key, text='Draft.') for key in items}, validation_errors=errors,
        source_quantity_reference_options=catalogs)
    audit, calls = {}, []

    class Gateway:
        discovery_workers = 4

        def generate_structured(self, messages, response_model, **kwargs):
            keys = tuple(response_model.model_fields)
            owned = [key for key in keys if key.startswith('item_')]
            calls.append(keys)
            scoped = json.loads(messages[-2]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            assert set(scoped['invalid_items']) == set(owned)
            assert scoped['evidence_blocks'] == evidence and scoped['locked_items'] == locked
            assert set(scoped['parallel_sibling_drafts']) == set(items) - set(owned)
            assert scoped['source_quantity_reference_options'] == {k: catalogs[k] for k in owned if k in catalogs}
            if fallback and owned == items[2:]:
                raise LLMStructuredOutputError('Truncated', response=LLMResponse(text='{"item_2":',
                    usage=LLMUsage(provider='mock', model='mock', finish_reason='length')))
            reply = {k: dict(label=k, text=['Amount: ', dict(quantity_ref='q0')] if k in catalogs else 'A claim.',
                evidence=[dict(ref=f'p{items.index(k) + 1}_b1')]) for k in owned}
            if 'title' in keys:
                reply['title'] = 'Corrected title'
            return response_model.model_validate(reply)

    response = generate_patch(Gateway(), [dict(role='system', content='Use the complete source.'),
        dict(role='user', content='context')], schema, context, audit)
    expected_calls = [(*items[:2], 'title'), tuple(items[2:])]
    if fallback:
        expected_calls.extend((key,) for key in items[2:])
        assert [record['requested_fields'] for record in audit['patch_partitions'][1]['capacity_partitions']
                ] == [[key] for key in items[2:]]
    assert sorted(calls) == sorted(expected_calls)
    expanded = expand_quantity_patch(response.model_dump(mode='json'), catalogs)
    assert [expanded[k]['text'] for k in items[:2]] == ['Amount: USD 1 million', 'Amount: USD 2 million']
    assert [expanded[k]['evidence'][0]['ref'] for k in items] == list(evidence)
    assert expanded['title'] == 'Corrected title' and 'item_5' not in expanded
