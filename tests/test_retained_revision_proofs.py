"""Only a freshly selected original passage may replace repeatedly mistyped proof."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent import retained_analysis as retained
from adaptive_document_agent.agent.retained_literal_proof_references import literal_proof_catalog
from adaptive_document_agent.agent.retained_page_revision import revise_retained_pages
from adaptive_document_agent.agent.retained_page_sources import AuthoredPageErrors, source_row_assurance, writer_context
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_source_citations import fixture


def test_direction_locations_remain_owned_after_the_display_normalizes_calendar_dates():
    from adaptive_document_agent.agent.retained_revision_drivers import authored_direction_offsets
    original = 'Inventories decreased. For the six months ended June 30, 2024, receivables decreased.'
    rendered = original.replace('June 30, 2024', '2024-06-30')
    start = rendered.rindex('decreased')
    issue = SimpleNamespace(code='direction_scope_ambiguous', target_component='message',
                            claim_start=start, claim_end=start + len('decreased'), offending_direction='decreased')
    located = original.rindex('decreased')
    assert authored_direction_offsets(original, rendered, [issue]) == [(located, located + len('decreased'))]
    assert authored_direction_offsets(original, rendered.replace('receivables', 'inventories'), [issue]) == []


@pytest.mark.parametrize('choice', ['source', 'decline', 'foreign', 'claims_changed'])
def test_repeated_invalid_quote_uses_one_source_bound_reference_then_revalidates_claims(choice):
    result, _, selection = fixture()
    source = result.document.pages[0]
    paragraph = 'The source reports revenue for the consolidated group.'
    source.text += '\n\n' + paragraph
    context = retained.selection_context(result, source_authoring=True)
    packet, aliases = writer_context(context)
    packet['source_row_assurance'] = source_row_assurance(result, aliases)
    owner = selection.ordered_insight_ids[0]
    retained_quote = {'page': source.page_number, 'text': 'Revenue RMB thousands'}
    invalid_quote = {'page': source.page_number, 'text': paragraph.replace('consolidated', 'whole consolidated')}
    original = selection.decisions[0].page
    edit = {'context_evidence': [retained_quote, invalid_quote]}
    first = {'edits': {owner: edit}}
    if choice == 'claims_changed':
        first = {'edits': {owner: {**edit, 'message_append': ['Total revenue was RMB 999999999 thousand.']}}}
    passages, _ = literal_proof_catalog(packet['source_pages'])
    ref, = [key for key, quote in passages.items() if quote.text == paragraph]
    selected = {'decline': None, 'foreign': 'p99_s0_e100'}.get(choice, ref)
    gw = gateway([first, {'edits': {owner: edit}}, {'quote_2': selected}])

    def revise():
        return revise_retained_pages(gw, result, packet, aliases, selection.model_dump(),
                                     {owner: ['Check the original consolidated scope.']})

    if choice == 'source':
        corrected = revise()[owner]
        assert [q.model_dump() for q in corrected.context_evidence] == [
            retained_quote, {'page': source.page_number, 'text': paragraph}]
        assert corrected.title == original.title and corrected.message == original.message
    elif choice == 'foreign':
        with pytest.raises(LLMStructuredOutputError):
            revise()
    else:
        with pytest.raises(AuthoredPageErrors) as rejected:
            revise()
        assert ('999999999' if choice == 'claims_changed' else 'Quote 2 does not bind') in str(rejected.value)
    assert [x['operation'] for x in gw.usage] == ['RetainedPageRevisions', 'RetainedPageRevisions', 'RetainedQuoteSelection']
    request = json.loads(gw.client.calls[-1][-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
    assert request['source_sha256'] == result.document.sha256 and request['insight_id'] == owner
    assert request['rejected_quotes'] == {'quote_2': invalid_quote}
    assert not original.context_evidence and retained.selected_record(result) is None


@pytest.mark.parametrize('fault', [None, 'uncertain', 'new_amount', 'foreign_proof', 'amount_in_span'])
def test_only_source_backed_qualitative_spans_can_move_out_of_numeric_copy(fault):
    from adaptive_document_agent.agent.retained_revision_drivers import revise_source_drivers
    from adaptive_document_agent.models.executive_brief import BriefQuote
    result, _, selection = fixture()
    page = selection.decisions[0].page
    owner = selection.ordered_insight_ids[0]
    literal = 'In FY2023, inventory movements absorbed cash while collections of receivables released cash.'
    result.document.pages[0].text += '\n\n' + literal
    page.context_evidence = [BriefQuote(page=234, text=literal)]
    original = 'The source reports revenue.'
    driver = 'In FY2023, the source attributes cash use to increased inventories and decreased receivables.'
    if fault == 'amount_in_span':
        driver += ' This expense totaled 12 dollars.'
        driver = driver.replace('receivables. This expense totaled', 'receivables totaling')
    page.message = original + ' ' + driver
    start = page.message.index('increased')
    context = retained.selection_context(result, source_authoring=True)
    packet, aliases = writer_context(context)
    packet['source_row_assurance'] = source_row_assurance(result, aliases)
    from adaptive_document_agent.agent.retained_page_revision import copy_contract_errors
    def validate(candidate):
        return copy_contract_errors({owner: candidate}, packet, aliases, result)

    claim = dict(scope='FY2023', description='attributes cash use to inventory absorption and a partial offset from receivables.',
                 proof_refs=['quote_1'])
    if fault == 'new_amount':
        claim['description'] += ' The offset was USD 12 thousand.'
    elif fault == 'foreign_proof':
        claim['proof_refs'] = ['unknown']
    gw = gateway([{'copy_1': None if fault == 'uncertain' else claim}])
    def revised():
        return revise_source_drivers(gw, owner, page, [(start, start+len('increased'))],
                                     result.document, 2000, validate)
    if fault == 'foreign_proof':
        with pytest.raises(LLMStructuredOutputError):
            revised()
    else:
        candidate = revised()
        if fault in {'uncertain','amount_in_span'}:
            assert candidate is None
        else:
            assert candidate.message == original and page.message == original + ' ' + driver
            assert candidate.source_context[0].quote.text == literal
            assert bool(validate(candidate)) == (fault == 'new_amount')
    assert [e['operation'] for e in gw.usage] == ['RetainedSourceAttributions']
