"""A full read can separate page furniture without reinterpreting any assertion."""
from copy import deepcopy
from threading import Event
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.summary_protocol import SummaryReadBatch, compile_ranges
from adaptive_document_agent.agent.summary_read_binding import bind_reading, line_coverage, reconcile_layout
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.services.llm import LLMGateway
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_summary_evidence_ranges import fixture


def case(pointer='See “Sample preparation” for details.', marker='– 42 –'):
    text = pointer + '\n\n\n' + marker + '\n'
    result, blocks, raw = fixture(text)
    raw['parts'][0].update(title='Methods pointer', reading_note='A pointer to the methods.',
                           facts=[], role='reference', last_ref='before_next')
    return result, blocks, raw


@pytest.mark.parametrize('pointer', ['See “Sample\npreparation” for details.', '请参阅《技术规格》。', 'See section 2.'])
@pytest.mark.parametrize('marker', ['– 19 –', '- xii -', 'Page 12', '— 24 —'])
def test_preserve_literal_navigation_and_page_marker_without_new_facts(pointer, marker):
    result, blocks, payload = case(pointer, marker)
    gateway = strict_gateway(deepcopy(payload))
    with (patch.object(LLMGateway, 'replays_responses', False),
          patch.object(gateway, 'supports_strict_schema', return_value=True)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert not outcome.error and len(gateway.client.calls) == 1
    reference, footer = outcome.parts
    assert (reference.role, footer.role) == ('reference', 'layout')
    assert not reference.facts and not footer.facts
    assert reference.source_text.strip() == pointer
    assert footer.source_text.strip() == marker
    assert reference.source_text + footer.source_text == blocks[0].text
    assert reference.end_line + 1 == footer.start_line
    assert reference.source_page == footer.source_page == blocks[0].page
    assert not any(line_coverage(outcome.parts, blocks)[0][key]
                   for key in ('missing_lines', 'overlap_lines', 'outside_lines'))
    record, = outcome.audit['attempts']
    assert record['submitted'] == payload
    action, = record['layout_reconciliation']
    assert action['action'] == 'separate_reference_footer'
    assert action['reference_id'] == reference.id and action['layout_id'] == footer.id
    assert action['proof']['basis'] == 'literal_terminal_page_marker'
    assert record['response']['parts'][0]['end_line'] == footer.end_line


@pytest.mark.parametrize('bad', ['(12)', '– 21%', '– (4) –', '15', 'Page 8 of 43', '– 9 –\nA qualification.',
                                 '2021', '– 4 –\n– 5 –', 'Total 8', 'page x', '8.50'])
def test_no_bare_value_mixed_line_or_unproved_suffix_is_discarded(bad):
    result, blocks, payload = case(marker=bad)
    gateway = strict_gateway(payload)
    with (patch.object(LLMGateway, 'replays_responses', False),
          patch.object(gateway, 'supports_strict_schema', return_value=True)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert outcome.error
    assert 'a standalone reference requires' in str(outcome.error)


@pytest.mark.parametrize('what', ['targeted', 'substantive', 'overlap', 'title', 'nonterminal', 'wrong_source',
                                  'wrong_page', 'no_result', 'no_evidence', 'edited', 'fact_index'])
def test_footer_cannot_be_used_to_repair_unrelated_errors_or_targeted_excerpts(what):
    result, blocks, raw = case()
    if what == 'substantive':
        result, blocks, raw = case('See section 2. Estimates may change.')
    response = compile_ranges(SummaryReadBatch.model_validate(raw), blocks, whole_batch_audit={})
    parts, errors = bind_reading(response, blocks, result, {})
    assert not errors
    if what == 'overlap':
        parts.append(parts[0].model_copy())
    if what == 'title':
        parts[0].role = 'heading'
    if what == 'nonterminal':
        result.document.pages[0].text += 'Further disclosures.'
    if what == 'wrong_source':
        result.document.pages[0].text = '!' + result.document.pages[0].text[1:]
    if what == 'wrong_page':
        parts[0].source_page += 1
    if what == 'no_evidence':
        result.document.pages.clear()
    if what == 'edited':
        parts[0].source_text += ' '
    if what == 'fact_index':
        parts[0].bound_fact_indices = (0,)
    audit = {}
    unchanged = reconcile_layout(parts, blocks, audit, targeted=what=='targeted',
                                result=None if what=='no_result' else result)
    assert unchanged == parts
    assert not audit.get('layout_reconciliation')
