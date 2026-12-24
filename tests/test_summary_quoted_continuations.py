"""A verbatim continuation may prove its physical endpoint on a whole-block read."""
from copy import deepcopy
from threading import Event
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.summary_protocol import SummaryReadBatch, compile_ranges, fragment_ref
from adaptive_document_agent.agent.summary_read_binding import bind_reading, line_coverage
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.models.summary import SummaryReview
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.summary_validation import reading_errors
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_summary_evidence_ranges import fixture, FUTURE, WRAPPED, FORECAST


BODY = "A permit remains valid while the holder\n   lives within the district."


def example(body=BODY, *, evidence=None, links=(), first=1, last=1):
    citation = evidence or ' '.join(body.split())
    result, blocks, raw = fixture(body + "\nNext topic", citation, citation, list(links))
    b, = blocks
    main, = raw['parts']
    main.update(first_ref=fragment_ref(b, first), last_ref=fragment_ref(b, last))
    following = fragment_ref(b, len(b.text.splitlines()))
    raw['parts'].append(dict(main, first_ref=following, last_ref=following,
                             title='Next topic', role='heading', facts=[]))
    return result, blocks, raw


@pytest.mark.parametrize('native', [False, True])
@pytest.mark.parametrize('body', [BODY, BODY.replace('within the', 'within\nthe'),
                                   '研究區域的測量包含\n近岸水域。'])
def test_complete_quote_fills_only_its_unowned_continuation(native, body):
    result, blocks, raw = example(body)
    gateway = strict_gateway(deepcopy(raw))
    with (patch.object(LLMGateway, 'replays_responses', False),
          patch.object(gateway, 'supports_strict_schema', return_value=native)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert outcome.error is None and len(gateway.client.calls) == 1
    attempt, = outcome.audit['attempts']
    assert attempt['submitted'] == raw
    entry, = attempt['quoted_continuations']
    assert entry['original_end_line'] == 1 and entry['end_line'] == len(body.splitlines())
    assert entry['original_last_ref'] == raw['parts'][0]['last_ref']
    scope = entry['block_quote']
    assert blocks[0].text[scope['start']:scope['end']] == scope['text'] == body
    main, following = outcome.parts
    assert main.source_text == body + '\n' and following.source_text == 'Next topic'
    assert main.facts[0].source_quote == body and following.start_line == main.end_line+1
    assert not line_coverage(outcome.parts, blocks)[0]['missing_lines']
    review = SummaryReview(document_id='source', document_sha256='hash', source_pages=[1],
        scope_ranges=[dict(start_page=1, end_page=1, reason='All pages')],
        source_blocks=blocks, parts=outcome.parts)
    assert not reading_errors(review, result)


def test_targeted_or_unscoped_excerpt_cannot_claim_unseen_lines():
    _, blocks, raw = example()
    with pytest.raises(ValueError, match='literal location'):
        compile_ranges(SummaryReadBatch.model_validate(raw), blocks)


@pytest.mark.parametrize('variant', [
    'occupied', 'competing', 'before', 'no_next', 'different_block', 'wrong_role', 'overlap',
    'changed', 'duplicate', 'extra_text', 'gap', 'different_sentence', 'partial', 'unknown',
])
def test_no_expansion_on_an_unproved_gap(variant):
    body = BODY
    if variant == 'duplicate':
        body += '\n' + BODY
    if variant == 'extra_text':
        body += ' Until further notice.'
    if variant == 'gap':
        body = body.replace('\n', '\n\n')
    if variant == 'different_sentence':
        body = body.replace('holder\n', 'holder.\n')
    if variant == 'partial':
        body += '\nTerms may change.'
    quote = ' '.join((body if variant in ('gap', 'different_sentence') else BODY).split())
    _, blocks, raw = example(body, evidence=quote)
    b, = blocks
    main, following = raw['parts']
    if variant == 'occupied':
        following['first_ref'] = fragment_ref(b, 2)
    if variant in ('competing', 'overlap'):
        ref = fragment_ref(b, 2 if variant == 'competing' else 1)
        raw['parts'].append(dict(following, first_ref=ref, last_ref=ref))
    if variant == 'before':
        main.update(first_ref=fragment_ref(b, 2), last_ref=fragment_ref(b, 2))
    if variant == 'no_next':
        raw['parts'].pop()
    if variant == 'different_block':
        other = b.model_copy(update=dict(id='independent'))
        blocks.append(other)
        ref = fragment_ref(other, 3)
        following.update(block_id=other.id, first_ref=ref, last_ref=ref)
    if variant == 'wrong_role':
        main['role'] = 'reference'
    if variant == 'changed':
        main['facts'][0]['evidence'] = quote.replace('within', 'outside')
    if variant == 'unknown':
        main['last_ref'] = 'unissued'
    audit = {}
    with pytest.raises(ValueError):
        compile_ranges(SummaryReadBatch.model_validate(raw), blocks, whole_batch_audit=audit)
    assert not audit


@pytest.mark.parametrize('alter', [True, False])
def test_value_links_still_require_full_numerical_proof(alter):
    links = deepcopy(FORECAST)
    if alter:
        links[0]['value_text'] = 'USD35 million'
    result, blocks, raw = example(WRAPPED, evidence=FUTURE, links=links, last=4)
    response = compile_ranges(SummaryReadBatch.model_validate(raw), blocks, whole_batch_audit={})
    parts, errors = bind_reading(response, blocks, result, {})
    if alter:
        assert errors
    else:
        assert not errors
        fact, = parts[0].facts
        assert fact.source_quote == WRAPPED
        assert [v.source_line for v in fact.value_evidence.values] == [3, 4]
