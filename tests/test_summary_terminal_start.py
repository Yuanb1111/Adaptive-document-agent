"""Exact ownership of a separately declared footer after a repeated boundary."""
from copy import deepcopy
from threading import Event
from unittest.mock import patch

import pytest
from adaptive_document_agent.agent.summary_protocol import SummaryReadBatch, compile_ranges, fragment_ref
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.services.llm import LLMGateway
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_summary_evidence_ranges import fixture


def repeated(marker):
    result, blocks, raw = fixture('A pending condition\nis still being assessed\n\n\n'+marker+'\n')
    body, = raw['parts']
    body.update(facts=[],last_ref='before_next')
    raw['parts'].append(dict(body,role='layout',title='End of page',reading_note='Printed page marker.'))
    return result, blocks, raw


@pytest.mark.parametrize('marker', ['Page 23','— iv —','– 5 –','- 87 -'])
def test_prove_only_the_printed_folio_and_keep_body_verbatim(marker):
    result, blocks, raw = repeated(marker)
    gateway = strict_gateway(deepcopy(raw))
    with (patch.object(LLMGateway,'replays_responses',False),
          patch.object(gateway,'supports_strict_schema',return_value=True)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert not outcome.error and len(gateway.client.calls) == 1
    body, tail = outcome.parts
    assert body.role == 'content' and tail.role == 'layout'
    assert body.source_text + tail.source_text == blocks[0].text
    assert tail.source_text.strip() == marker and body.end_line + 1 == tail.start_line
    record, = outcome.audit['attempts']
    assert record['submitted'] == raw
    proof, = record['terminal_layout_starts']
    assert proof['first_ref'] == fragment_ref(blocks[0],5)
    assert proof['proof']['basis'] == 'literal_terminal_page_marker'


@pytest.mark.parametrize('bad',['12','8.5','– 4% –','(12)','8 –','Page name','- (12) -',
                                'Page 8\nA limitation','amended','missing','partial','no_result',
                                'not_last','another_topic','facts','crossing_quote','wrong_block'])
def test_no_other_repeated_endpoint_can_be_normalized(bad):
    result, blocks, raw = repeated(bad if bad not in {
        'amended','missing','partial','no_result','not_last','another_topic','facts','crossing_quote','wrong_block'
    } else 'Page 9')
    body, tail = raw['parts']
    if bad == 'amended':
        result.document.pages[0].text += 'Further information'
    if bad == 'missing':
        result.document.pages.clear()
    if bad == 'not_last':
        raw['parts'].append(dict(tail,first_ref=fragment_ref(blocks[0],5)))
    if bad == 'wrong_block':
        tail['block_id'] = 'not_issued'
    if bad == 'another_topic':
        tail['role'] = 'content'
    if bad in ('facts','crossing_quote'):
        (tail if bad == 'facts' else body)['facts'] = [
            dict(label='Claim',text='Pending',evidence='assessed\n\n\nPage 9',value_links=[])]
    with pytest.raises(ValueError):
        compile_ranges(SummaryReadBatch.model_validate(raw), blocks,
                       whole_batch_audit=None if bad == 'partial' else {},
                       result=None if bad == 'no_result' else result)
