"""Separate source pointers from assertions without dropping page coverage."""
from copy import deepcopy
from threading import Event
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.compact_summary import compact_input
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.models.summary import SummaryFact
from adaptive_document_agent.services.introduction_audience import audience_part_ids
from adaptive_document_agent.services.llm import LLMResponse
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.summary_reference import standalone_reference
from adaptive_document_agent.services.summary_source import source_blocks
from adaptive_document_agent.services.summary_validation import reading_errors
from tests.test_summary_line_recovery_v114 import Responses, assert_complete, fixture


def reading(text, role='content', *, supplied_fact=False, explicit=True, note=None):
    result, _, _, make = fixture()
    body = 'Cedar provides scheduling software for manufacturing teams.'
    page = result.document.pages[0]
    page.text = f'SUMMARY\n{body}\n{text}\n'
    blocks = source_blocks(result, [1])
    rows = [make(1, 1, 'heading'), make(2, 2, 'content', body, 2),
            make(3, len(page.text.splitlines()), role, text if supplied_fact else '', 3)]
    for row in rows:
        row['block_id'] = blocks[0].id
    if not explicit:
        del rows[-1]['facts']
    if note:
        rows[-1]['reading_note'] = note
    before = deepcopy(rows)
    client = Responses([rows])
    client.settings = SimpleNamespace(stop_on_first_error=True)
    outcome = _read_batch(client, result, blocks, Event())
    assert len(client.calls) == 1 and rows == before
    return result, blocks, outcome


@pytest.mark.parametrize('role', ['content', 'reference'])
@pytest.mark.parametrize('text', [
    'See “Engineering — Controls” for details.',
    'For more information, please refer to "Future\nOperations" in this report.',
    'See pages 21–26.',
    'Please see Note 3.',
    '詳情請參閱本文件「系統設計」一節。',
    '详见《数据管理》部分。',
])
def test_only_literal_pointers_keep_ownership_without_becoming_slide_facts(role, text):
    result, blocks, outcome = reading(text, role, note='This line directs readers to a separate section.')
    review = assert_complete(result, blocks, outcome)
    pointer = review.parts[-1]
    assert pointer.role == 'reference' and not pointer.facts
    assert pointer.source_text == text + '\n' and pointer.source_page == 1
    assert ''.join(p.source_text for p in review.parts) == blocks[0].text
    assert audience_part_ids(review) == {review.parts[1].id}
    payload, _ = compact_input(review)
    assert pointer.id not in str(payload)
    audit = outcome.audit['attempts'][0]
    assert audit['source_roles'][0]['original_role'] == role
    assert not audit['line_coverage'][0]['missing_lines']


def test_unconfirmed_reference_keeps_its_original_editorial_ownership():
    result, blocks, outcome = reading('For further details, see “Controls”.')
    review = assert_complete(result, blocks, outcome)
    part = review.parts[-1]
    assert part.id in audience_part_ids(review)
    assert part.role == 'content' and part.facts[0].evidence_only
    assert part.facts[0].source_quote == part.source_text.strip()


@pytest.mark.parametrize('text', [
    'Production halted. See “Operations” for details.',
    'See “Operations” for details. Production halted.',
    'See “Costs” for details if sales rise.',
    'For details, see “Costs” and “Sales”. Net income increased.',
    'See “Revenue increased 10%” for details.',
    'See “ ” for details.',
    'See “Systems” for details.\nThere are 5 products.',
    '有关详情，请参阅「运营」。本期收入下降。',
    'Please refer to the table below.',
    'We recorded a negative margin.',
])
def test_pointer_role_cannot_exempt_mixed_or_unverified_content(text):
    assert not standalone_reference(text)
    _, _, outcome = reading(text, 'reference')
    assert outcome.error and 'Page 1, lines 3-' in str(outcome.error)
    assert not outcome.parts and len(outcome.audit['attempts']) == 1


def test_supplied_mixed_fact_remains_bound_to_its_original_source():
    text = 'Revenue rose 12%. See “Operations” for details.'
    result, blocks, outcome = reading(text, supplied_fact=True)
    review = assert_complete(result, blocks, outcome)
    part = review.parts[-1]
    assert part.role == 'content' and part.id in audience_part_ids(review)
    assert part.facts[0].source_quote == text and not part.facts[0].evidence_only


@pytest.mark.parametrize('role', ['content', 'transition'])
def test_bridge_is_held_for_the_editor_and_stays_in_scope(role):
    text = 'The following table describes the applicable conditions.'
    result, blocks, outcome = reading(text, role)
    review = assert_complete(result, blocks, outcome)
    part = review.parts[-1]
    assert part.role == 'content' and part.id in audience_part_ids(review)
    fact, = part.facts
    assert fact.evidence_only and fact.source_quote == fact.text == text
    assert len(outcome.audit['attempts']) == 1


def test_revalidation_cannot_promote_a_pointer_to_a_fact_or_hide_substance():
    result, blocks, outcome = reading('See “Contents” for details.', 'reference')
    review = assert_complete(result, blocks, outcome)
    pointer = review.parts[-1]
    pointer.facts = [SummaryFact(label='Claim', text='Sales grew.',
                                 source_quote=pointer.source_text.strip(), source_pages=[1])]
    assert any('literal pointer' in e for e in reading_errors(review, result))
    pointer.facts = []
    review.parts[1].role = 'reference'
    review.parts[1].facts = []
    assert any('lines 2-2' in e for e in reading_errors(review, result))


def test_omitted_facts_field_cannot_silently_authorize_unread_content():
    _, _, outcome = reading('Supply depends on customer training.', explicit=False)
    assert outcome.error and 'Page 1, lines 3-3' in str(outcome.error)


def test_first_format_error_cannot_enter_a_format_repair_or_a_second_read():
    result, blocks, _, _ = fixture()
    exc = LLMStructuredOutputError('bad response', response=LLMResponse(text='{}'))
    client = Responses([exc])
    client.settings = SimpleNamespace(stop_on_first_error=True)
    outcome = _read_batch(client, result, blocks, Event())
    assert outcome.error is exc and len(client.calls) == 1
    assert outcome.audit['attempts'][0]['format_repair']['status'] == 'disabled'
    assert outcome.audit['failure_kind'] == 'format'


def test_short_bridge_needs_verified_copy_even_when_too_short_for_a_slide_quote():
    result, blocks, outcome = reading('Below:', role='transition')
    review = assert_complete(result, blocks, outcome)
    fact, = review.parts[-1].facts
    assert fact.evidence_only and fact.text == fact.source_quote == 'Below:'


def test_first_validation_failure_stops_other_reading_batches_even_with_parallel_slots(monkeypatch):
    from adaptive_document_agent.agent import summary_reader
    from adaptive_document_agent.models.summary import SummaryReview
    result, blocks, rows, _ = fixture()
    rows[1].update(role='reference', facts=[])
    client = Responses([rows])
    client.settings = SimpleNamespace(stop_on_first_error=True)
    client.discovery_workers = 4
    failures = []
    client.record_validation_failure = failures.append
    review = SummaryReview(document_id=result.document.document_id, document_sha256=result.document.sha256,
                           source_pages=[1], source_blocks=blocks)
    monkeypatch.setattr(summary_reader, 'reading_batches', lambda _: [blocks, blocks, blocks])
    with pytest.raises(ValueError, match='literal pointer'):
        summary_reader.read_summary(client, result, review)
    assert len(client.calls) == len(review.read_audits) == len(failures) == 1
    assert failures[0]['validation'] == 'summary_reading' and failures[0]['source_pages'] == [1]
    assert 'Page 1, lines 3-3' in failures[0]['errors'][0]
