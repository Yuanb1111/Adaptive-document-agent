"""An aggregate retry cannot discard a valid correction from another page."""
from copy import deepcopy
import json

from adaptive_document_agent.agent.retained_analysis import selection_context
from adaptive_document_agent.agent.retained_page_revision import revise_retained_pages
from adaptive_document_agent.agent.retained_page_sources import source_row_assurance, writer_context
from adaptive_document_agent.utils.record_encoding import decode_records
from tests.test_reported_source_context import paraphrased
from tests.test_retained_analysis_v216 import gateway


def test_retry_preserves_valid_scope_but_replaces_unbound_proof_and_overlong_copy():
    result, selection = paraphrased()
    iid = selection.ordered_insight_ids[0]
    decision = selection.decisions[0]
    corrected_page = decision.page.model_dump(mode='json')
    decision.page.source_context[0].scope = 'FY2025'
    for other in ('cash', 'expenses'):
        result.insights.append(result.insights[0].model_copy(update={'id': other}))
        selection.decisions.append(decision.model_copy(deep=True, update={'insight_id': other}))
        selection.ordered_insight_ids.append(other)
    context = selection_context(result, source_authoring=True)
    packet, aliases = writer_context(context)
    packet['source_row_assurance'] = source_row_assurance(result, aliases)
    unbound = deepcopy(corrected_page)
    unbound['source_context'][0]['quote']['text'] = 'This source does not contain the quotation.'
    initial = dict(pages={iid: corrected_page, 'expenses': unbound},
                   edits={'cash': dict(message_append=['X' * 1995])})
    final = dict(edits={iid: dict(message_append=['This later version leaves the old scope.']),
                        'cash': dict(message_append=['The source describes the cash position.']),
                        'expenses': dict(message_append=['The company reports its expenses.'])})
    llm = gateway([initial, final])
    revised = revise_retained_pages(llm, result, packet, aliases, selection.model_dump(mode='json'),
                                    {key: ['Clarify the reported scope.'] for key in selection.ordered_insight_ids})
    assert revised[iid].model_dump(mode='json') == corrected_page
    assert revised['cash'].message.endswith('The source describes the cash position.')
    assert revised['expenses'].message.endswith('The company reports its expenses.')
    assert revised['expenses'].source_context[0].quote.text != unbound['source_context'][0]['quote']['text']
    retry = decode_records(json.loads(llm.client.calls[1][-1]['content'].split('\n',1)[1].rsplit('\n',1)[0]))
    assert set(retry['pages_to_correct']) == {iid, 'cash', 'expenses'}
    assert len(llm.client.calls) == 2
