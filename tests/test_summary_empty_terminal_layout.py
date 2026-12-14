"""An invented empty EOF record cannot own, hide or change a real source line."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.summary_reader import SummaryReadBatch
from adaptive_document_agent.agent.summary_span_ownership import quarantine_empty_terminal_layout


def sample():
    block=SimpleNamespace(id='b',text='First literal source line.\nSecond literal source line.\nThird literal source line.')
    content=dict(block_id='b',start_line=1,end_line=3,title='Terms',role='content',
        reading_note='The supplied terms.',facts=[dict(label='Terms',text='First literal source line.',
            quote_start_line=1,quote_end_line=1)])
    tail=dict(block_id='b',start_line=4,end_line=4,title='Blank layout',role='layout',
              reading_note='Blank layout after the source.',facts=[])
    return block,SummaryReadBatch(parts=[content,tail])


@pytest.mark.parametrize('end', [3, 4])
def test_quarantine_retains_exact_original_facts_and_all_real_ownership(end):
    block,response=sample();before=deepcopy(response);record={}
    response.parts[-1].end_line = before.parts[-1].end_line = end
    fixed=quarantine_empty_terminal_layout(response,[block],record)
    assert fixed.parts==response.parts[:1] and response==before
    assert record['quarantined_empty_terminal_layout']==[response.parts[1].model_dump(mode='json')]


@pytest.mark.parametrize('end', [3, 4])
@pytest.mark.parametrize('defect',['content','heading','facts','far_endpoint','crossing','gap','overlap','unknown','reversed_body'])
def test_real_missing_overlapping_or_substantive_source_is_never_repaired_by_quarantine(defect, end):
    block,response=sample();tail=response.parts[-1];tail.end_line=end
    if defect in {'content','heading'}:tail.role=defect
    elif defect=='facts':tail.facts=deepcopy(response.parts[0].facts)
    elif defect=='far_endpoint':tail.start_line=tail.end_line=5
    elif defect=='crossing':tail.start_line=3
    elif defect=='reversed_body':tail.end_line=2
    elif defect=='gap':response.parts[0].end_line=2
    elif defect=='overlap':response.parts.insert(1,response.parts[0].model_copy(deep=True))
    else:tail.block_id='unknown'
    before=deepcopy(response);record={}
    assert quarantine_empty_terminal_layout(response,[block],record)==before and not record


def test_full_reread_keeps_verified_page_marker_and_rejects_empty_eof_annotation():
    from threading import Event
    from adaptive_document_agent.agent.summary_reader import _read_batch
    from tests.test_summary_line_recovery_v114 import Responses, assert_complete, fixture

    result, blocks, rows, part = fixture()
    rows[2]['end_line'] = 5
    rows[-1] = part(6, 7, 'content')
    rows.insert(2, part(4, 4, 'layout'))
    rows.insert(1, part(2, 2, 'layout'))
    rows.append(part(8, 7, 'layout'))
    client = Responses([rows, rows])
    outcome = _read_batch(client, result, blocks, Event())
    review = assert_complete(result, blocks, outcome)
    assert len(client.calls) == 2
    marker, = [p for p in review.parts if p.end_line == 7]
    assert marker.role == 'layout' and marker.source_text == '\n-- i --' and not marker.facts
    audit = outcome.audit['attempts'][-1]
    assert audit['quarantined_empty_terminal_layout'] == [rows[-1]]
    assert audit['terminal_page_markers'][0]['original_part'] == rows[-2]
    assert audit['response']['parts'] == rows
