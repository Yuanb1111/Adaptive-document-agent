"""A newly required addition at a full brief gets one scoped edit and a fresh verdict."""
import json

import pytest

from adaptive_document_agent.agent.source_integration_review import (
    SourceIntegrationReview, resolved_source_check_ids, review_supplementary_sources,
)
from adaptive_document_agent.agent.source_integration_resume import first_addition_repair
from adaptive_document_agent.models.executive_brief import ExecutiveBriefItem
from tests.test_budget_output_v145 import gateway, response
from tests.test_source_completion_capacity_v173 import _audit
from tests.test_source_integration_bindings_v206 import case


def full_case():
    result, draft = case()
    for label in ('Orders', 'Capacity'):
        text = f'{label} remained uncertain.'
        result.document.pages[0].text += '\n' + text
        result.executive_brief.items.append(ExecutiveBriefItem(
            label=label, text=text, evidence=[dict(page=1, text=text)]))
    for n, decision in enumerate(draft.decisions):
        decision.brief_item_indexes = [n + 5]
    return result, draft


def wire(draft):
    raw = draft.model_dump(mode='json')
    for group in ('decisions', 'additions'):
        for i, record in enumerate(raw[group], 1):
            record['evidence'][0]['text'] = f'@lines[{i}-{i}]'
    return raw


def review(contracts, outlook, *, accept=False):
    return SourceIntegrationReview(verdicts=[
        dict(section_id='contracts', accepted=accept, reason=contracts),
        dict(section_id='outlook', accepted=accept, reason=outlook)])


def packet(messages, key):
    for message in messages:
        if message['content'].startswith('<UNTRUSTED_DOCUMENT_CONTENT>\n'):
            value = json.loads(message['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            if key in value:
                return value[key]
    raise AssertionError(f'Missing packet for {key}')


@pytest.mark.parametrize('initial', ['covered', 'omit'])
@pytest.mark.parametrize('outcome', ['accepted', 'rejected', 'invented', 'strict'])
def test_first_copy_in_final_slot_has_one_addressed_edit_and_no_automatic_approval(initial, outcome):
    result, draft = full_case()
    original = result.executive_brief.model_copy(deep=True)
    document = result.document.model_copy(deep=True)
    first = wire(draft)
    first['additions'].pop()
    first['decisions'][1].update(disposition=initial, brief_item_indexes=[2] if initial == 'covered' else [])
    new = wire(draft)
    if outcome != 'strict':
        new['additions'][1]['text'] *= 14
        assert len(new['additions'][1]['text']) > 550
    old_review = review('Retain the cancellation scope.', 'Renewals qualify the forecast.')
    latest = review('State who may cancel.', 'Keep the renewal condition.')
    outputs = [response(json.dumps(first)), response(old_review), response(json.dumps(new))]
    if outcome != 'strict':
        outputs.append(response(json.dumps({'addition_1_text': 'Renewals affect demand.'})))
    outputs.append(response(latest))
    if outcome != 'strict':
        items = wire(draft)['additions']
        if outcome == 'invented':
            items[1]['text'] += ' Invented amount 9865162.'
        outputs.append(response(json.dumps(dict(item_5=items[0], item_6=items[1]))))
        if outcome != 'invented':
            outputs.append(response(review('Checked the contract.', 'Checked the forecast.',
                                           accept=outcome == 'accepted')))
    llm, client = gateway(outputs)
    llm.settings.stop_on_first_error = outcome == 'strict'
    merged = review_supplementary_sources(llm, result, result.executive_brief)
    expected = ['SourceIntegrationDraft', 'SourceIntegrationReview', 'SourceIntegrationDraft']
    if outcome != 'strict':
        expected.append('SourceAdditionCopy')
    expected.append('SourceIntegrationReview')
    if outcome != 'strict':
        expected.append('ReopenedSourceAdditions')
        if outcome != 'invented':
            expected.append('SourceIntegrationReview')
    assert [row['operation'] for row in llm.usage] == expected and not client.outputs
    status, audit = _audit(result)
    if outcome != 'strict':
        compressed = packet(client.requests[3][0], 'fields_to_replace')['addition_1_text']
        assert compressed['prior_review_questions'] == [old_review.verdicts[1].reason]
        assert compressed['target_characters'] == compressed['maximum_characters'] == 550
        edit = packet(client.requests[5][0], 'items_to_revise')
        assert audit['attempts'][-2]['first_inclusion_repair']
        assert set(edit) == {'item_5', 'item_6'}
        for i, verdict in enumerate(latest.verdicts, 5):
            assert edit[f'item_{i}']['current_objections'] == {verdict.section_id: verdict.reason}
        assert audit['attempts'][-1]['edited_addition_indexes'] == [5, 6]
    if outcome == 'accepted':
        assert status == 'source_integration_review'
        assert resolved_source_check_ids(result, merged) == {'contracts', 'outlook'}
        assert merged.items[:5] == original.items and merged.items[5:] == draft.additions
        final = client.requests[-1][0]
        assert [row['item'] for row in packet(final, 'merged_brief_items')] == merged.model_dump(mode='json')['items']
        assert {check['section_id'] for check in packet(final, 'checks')} == {'contracts', 'outlook'}
    else:
        assert status == 'source_integration_unresolved'
        assert not resolved_source_check_ids(result, merged) and merged == original
    assert result.document == document and result.executive_brief == original


def test_edit_needs_a_newly_rejected_inclusion_with_no_overlap_with_accepted_items():
    _, current = full_case()
    verdicts = {v.section_id: v for v in review('Check scope.', 'Check basis.').verdicts}
    old = current.model_copy(deep=True)
    assert first_addition_repair((old, verdicts), current, verdicts, 5) == []
    old.decisions[1].disposition = 'covered'
    old.decisions[1].brief_item_indexes = [1]
    old.additions.pop()
    assert first_addition_repair((old, verdicts), current, verdicts, 4) == []
    accepted = {**verdicts, 'contracts': verdicts['contracts'].model_copy(update={'accepted': True})}
    assert first_addition_repair((old, verdicts), current, accepted, 5) == ['outlook']
    current.decisions[0].brief_item_indexes.append(6)
    assert first_addition_repair((old, verdicts), current, accepted, 5) == []
