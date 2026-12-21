"""The source spelling and ownership of a label must survive every validation pass."""
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent import retained_analysis_review as reviews
from adaptive_document_agent.agent.exhibit_wording import original_span
from adaptive_document_agent.services.llm import LLMSettings
from adaptive_document_agent.services.llm.reasoning_policy import request_reasoning_policy
from tests.test_exhibit_declarations import example, compile_page, words
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_retained_analysis_v216 import prepared, verdict


def test_gaps_are_preserved_even_if_attached_to_the_label():
    data = example()
    data['judgment']['wording'] = words('Can', ' volunteer growth ', 'cover outreach while expanding beyond current sites?')
    data['judgment']['arguments'][0].update(phrase='Volunteer Growth', term='GROWTH')
    facts = compile_page(data)
    assert facts.narrative == compile_page(example()).narrative
    assert facts.decision.mention.text == 'volunteer growth'
    assert facts.decision.mention.start == 4
    assert facts.objectives[0].text == 'growth' and facts.objectives[0].subject == 'volunteer growth'
    assert facts.narrative[facts.objectives[0].start:facts.objectives[0].end] == 'growth'
    assert facts.bound_decision.direction_view(facts.narrative) == compile_page(example()).bound_decision.direction_view(facts.narrative)


def test_distinct_short_labels_retain_precise_row_scope_and_field_evidence():
    data = example()
    data['judgment'].update(subject='Paid staff hours',wording=words('Can staff ', 'hours', ' cover all shifts?'),arguments=[])
    data['qualification'].update(subject='Volunteer hours',wording=words('Volunteer ', 'hours', ' are uncertain.'),modifiers=[])
    facts = compile_page(data)
    assert facts.decision.subject != facts.limitation.subject
    assert facts.decision.mention.text == facts.limitation.mention.text == 'hours'
    assert facts.decision.evidence[0].page == 5 and facts.limitation.evidence[0].page == 6


def test_compound_terms_cannot_be_declared_twice_with_different_local_offsets():
    data=example()
    data['judgment'].update(subject='Training', wording=words('Can ', 'training', ' cover peer-to-peer support?'),
        arguments=[dict(phrase='peer-to-peer support', term=t, role='proposed_activity', passage='p5.1')
                   for t in ['peer-to-peer','to']])
    with pytest.raises(ValueError, match='overlapping'):
        compile_page(data)


@pytest.mark.parametrize('body,fragment', [('growth vs Growth', 'growth'), ('Maß', 'mas'), ('training','  '),
    ('employable', 'employed'), ('Growth and GROWTH','Growth'), ('AB','A B')])
def test_multiple_matches_partial_codepoints_and_semantic_guesses_are_rejected(body, fragment):
    with pytest.raises(ValueError):
        original_span(body,fragment)


def test_unicode_case_mapping_keeps_original_character_coordinates():
    body='Straße and Maße.'
    a,b=original_span(body,'MASSE')
    assert (a,b)==(11,15) and body[a:b]=='Maße'
    assert original_span(body,'AND')==(7,10)


def test_only_strict_exhibit_copy_preserves_the_provider_default():
    for strict in (True,False):
        settings=LLMSettings(provider='openai',model='gpt-6-luna',stop_on_first_error=strict)
        policy=request_reasoning_policy(settings,stage='presentation',operation='SelectedExhibitCopy',model=settings.model)
        assert policy['options']==({} if strict else {'reasoning_effort':'low'})
        assert policy['budget_version'] and 'output_token_limit' not in policy
        other=request_reasoning_policy(settings,stage='presentation',operation='SourcePrioritySelection',model=settings.model)
        assert other['options']=={'reasoning_effort':'low'}


def test_strict_review_records_first_rejection_before_attempting_any_correction():
    result,_=prepared()
    gw=strict_gateway(verdict(result,accepted=False),'no second call')
    with patch('adaptive_document_agent.agent.retained_selection_feedback.can_retry_source_review',
               side_effect=AssertionError('No correction budget')):
        with pytest.raises(ValueError,match='evidence review rejected'):
            reviews.review_retained_analysis(gw,result,repair_copy=True)
    assert len(gw.client.calls)==1
    assert gw.validation_failure['validation']=='retained_analysis_review'


def test_strict_review_never_resubmits_a_prepared_failure():
    gw=strict_gateway('must not call')
    with pytest.raises(ValueError,match='earlier review'):
        reviews.review_retained_analysis(gw,None,repair_copy=True,initial_failure=ValueError('earlier review'))
    assert not gw.client.calls
