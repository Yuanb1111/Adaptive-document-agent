import pytest

from adaptive_document_agent.agent.brief_numeric_revision import choose_numeric_wording
from adaptive_document_agent.agent.linked_decision_brief import NumericDecisionRevision
from tests.test_compact_summary_v111 import fixture


@pytest.mark.parametrize('references,alternative,prefer_alternative', [
    (['row', 'header'], 'The timing of the service expansion remains uncertain.', False),
    (['row'], 'The timing of the service expansion remains uncertain.', True),
    (['row'], 'The timing of the 2023 service expansion remains uncertain.', False),
    (['row', 'unknown'], 'The timing of the service expansion remains uncertain.', False),
])
def test_numeric_candidate_needs_its_own_source(references, alternative, prefer_alternative):
    result, _, _ = fixture(2)
    page = result.document.pages[0]
    blocks = {'header': dict(page=page.page_number, text='Reporting year: 2024.'),
              'row': dict(page=page.page_number, text='Service expansion is planned. The timing is uncertain.')}
    page.text = '\n'.join(b['text'] for b in blocks.values())
    primary = 'In 2024, the timing of the service expansion remains uncertain.'
    proposal = NumericDecisionRevision(heading='Service expansion', judgment=primary,
        qualitative_alternative=alternative, source_block_ids=references, exhibit_ids=['timing'])
    actual = choose_numeric_wording(proposal, blocks, result)
    assert actual.judgment == (alternative if prefer_alternative else primary)
    assert actual.source_block_ids == references and actual.exhibit_ids == ['timing']
    assert 'qualitative_alternative' not in actual.model_dump()


@pytest.mark.parametrize('primary_length', [80, 532])
def test_oversized_alternative_cannot_break_a_proposal_or_enter_the_brief(primary_length):
    from adaptive_document_agent.agent.linked_decision_brief import DecisionPoint
    from pydantic import ValidationError
    result, _, _ = fixture(2)
    page = result.document.pages[0]
    page.text = 'Service expansion is planned. The timing is uncertain.'
    blocks = {'row': dict(page=page.page_number, text=page.text)}
    primary = 'A' * primary_length
    proposal = NumericDecisionRevision(heading='Service expansion', judgment=primary,
        qualitative_alternative='B' * 480, source_block_ids=['row'], exhibit_ids=['timing'])
    chosen = choose_numeric_wording(proposal, blocks, result)
    assert chosen.judgment == primary and 'qualitative_alternative' not in chosen.model_dump()
    if primary_length > 475:
        with pytest.raises(ValidationError):
            DecisionPoint.model_validate(chosen.model_dump())
    else:
        assert DecisionPoint.model_validate(chosen.model_dump()).judgment == primary
    with pytest.raises(ValidationError):
        NumericDecisionRevision.model_validate({**proposal.model_dump(), 'qualitative_alternative': 'B' * 1801})
