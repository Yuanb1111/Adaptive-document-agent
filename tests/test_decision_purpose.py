"""Keep resource-allocation goals separate from observed movements."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.exhibit_diagnostics import _locations
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from adaptive_document_agent.validation.decision_purpose import mask_purpose_nouns, purpose_spans
from adaptive_document_agent.validation.direction_scope import nonhistorical_direction
from tests.test_topic_coverage_review import _observation


def issues(copy, *, mixed=True, metric='Available hours'):
    rows = [_observation(metric, 'FY2021', 200), _observation(metric, 'FY2022', 150)]
    if mixed:
        rows += [_observation(metric, '6M2022', 65, basis='6M'),
                 _observation(metric, '6M2023', 80, basis='6M')]
    slide = PresentationSlide(id='s', slide_type='analysis', title=metric, message=copy)
    before = slide.model_dump(), [r.model_dump() for r in rows]
    errors = ClaimValidator().validate_slide(slide, rows)
    assert before == (slide.model_dump(), [r.model_dump() for r in rows])
    return errors


@pytest.mark.parametrize('copy,words', [
    ('Check whether the budget can meet commitments while maintaining investment in growth and operations.',
     ['growth']),
    ('Assess if the fund could maintain services, while allocating capital to expansion and training.',
     ['expansion']),
    ('Decide whether capacity will support research, expansion and operations.', ['expansion']),
    ('Assess whether staffing could fund growth and service improvement.', ['growth', 'improvement']),
    ('Determine whether the program can continue investing in maintenance and network expansion.',
     ['expansion']),
    ('Check whether available resources will cover spending on business growth initiatives.', ['growth']),
    ('Consider if the reserve would provide funding for operations or expansion.', ['expansion']),
    ('Test whether the team can sustain expansion without relying on grants.', ['expansion']),
])
def test_allocation_lists_keep_their_governing_modal(copy, words):
    spans = sorted(purpose_spans(copy))
    assert [copy[i:j] for i, j in spans] == words
    assert all(nonhistorical_direction(copy, i, j) for i, j in spans)
    assert len(mask_purpose_nouns(copy)) == len(copy)
    assert issues(copy) == []
    assert issues(copy, mixed=False, metric='Budget') == []


@pytest.mark.parametrize('copy', [
    'Check whether investment growth can continue.',
    'Review whether investment in growth increased.',
    'Check whether funds can support growth in hours.',
    'Assess whether revenue can support reported growth.',
    'Check whether expenses can explain investment growth.',
    'Test whether capacity can support investment in growth from FY2021 to FY2022.',
    'Inspect whether staffing could support growth of 20%.',
    'Review whether the company can sustain year-on-year growth.',
    'Determine whether the agency can fund operations. It reported growth.',
    'Review whether the agency can fund operations; investment in growth continued.',
    'Check whether it could fund operations and growth, up 25%.',
    'Check whether staffing could support historical growth in operating hours.',
    'The group reported investment in growth and operations.',
    'Decide whether they can support growth last year.',
])
def test_historical_or_unbound_nouns_still_require_evidence(copy):
    start = copy.index('growth')
    assert purpose_spans(copy) == set()
    assert not nonhistorical_direction(copy, start, start + 6)
    assert any(i.offending_direction == 'growth' for i in issues(copy))


@pytest.mark.parametrize('mixed', [True, False])
@pytest.mark.parametrize('reverse', [True, False])
def test_same_word_in_both_fields_reports_only_the_claim(mixed, reverse):
    purpose = 'Check whether staffing can meet demand while retaining investment in growth and operations.'
    claim = 'Available hours showed growth.'
    judgment, qualification = (claim, purpose) if reverse else (purpose, claim)
    copy = judgment + ' ' + qualification
    error, = issues(copy, mixed=mixed)
    assert error.code == 'directional_contradiction'
    start = copy.index(claim) + claim.index('growth')
    assert (error.claim_start, error.claim_end) == (start, start + 6)
    assert 'Auto-repairing' not in error.message
    page = SimpleNamespace(judgment=judgment, qualification=qualification)
    assert _locations(page, error.model_dump()) == [
        dict(field='judgment' if reverse else 'qualification',
             start=claim.index('growth'), end=claim.index('growth') + 6)]


@pytest.mark.parametrize('subject', ['hours', 'available hours'])
def test_separate_predicate_after_allocation_is_still_checked(subject):
    copy = f'Check if the team can invest in growth and {subject} rose.'
    start = copy.index('growth')
    assert purpose_spans(copy) == {(start, start + 6)}
    error, = issues(copy)
    assert error.offending_direction == 'rose'
    assert copy[error.claim_start:error.claim_end] == 'rose'


def test_independent_verb_and_dated_result_in_same_component():
    copy = ('Check whether staffing can fund expansion, but available hours '
            'increased from FY2021 to FY2022.')
    error, = issues(copy)
    assert error.offending_direction == 'increased'
    assert copy[error.claim_start:error.claim_end] == 'increased'
    assert not issues(copy.replace('increased', 'decreased'))


def test_caption_spans_do_not_point_back_to_narrative():
    page = SimpleNamespace(judgment='Test growth.', qualification='Check growth.')
    text = page.judgment + ' ' + page.qualification + ' Reported growth.'
    issue = dict(offending_direction='growth', target_component='message')
    assert len(_locations(page, issue)) == 2
    start = text.rindex('growth')
    assert _locations(page, dict(issue, claim_start=start, claim_end=start+6)) == []
