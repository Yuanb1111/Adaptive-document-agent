"""A source metric name is not itself a temporal predicate."""
from copy import deepcopy

import pytest

from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from tests.test_topic_coverage_review import _observation


def observations(label, *, split):
    rows = [_observation(label, period, value) for period, value in
            [('FY2021', 9_500), ('FY2022', 146_942), ('FY2023', -187_427)]]
    if split:
        for row in rows:
            row.parent_section = '..... NET INCREASE/(DECREASE) IN'
            row.dimensions['section'] = row.parent_section
    return rows


@pytest.mark.parametrize('clause,word,expected', [
    ('Require sustained operating improvement before treating it as evidence.', 'improvement', True),
    ('Rely on it for expansion only if funding is available.', 'expansion', True),
    ('Test whether listing and expansion-related spending could recur.', 'expansion', True),
    ('Review if growth-related costs might recur.', 'growth', True),
    ('Test whether expansion could recur.', 'expansion', False),
    ('Expansion-related spending increased from FY2022 to FY2023.', 'increased', False),
    ('Check whether expansion-related costs rose.', 'expansion', False),
    ('Operations showed sustained improvement before reporting.', 'improvement', False),
    ('Require improvement from FY2021 to FY2023 before deciding.', 'improvement', False),
    ('The company reported expansion only if volumes rose.', 'expansion', False),
    ('Test whether staffing can support training and expansion without relying on grants.', 'expansion', True),
    ('Assess whether available hours could fund maintenance and growth.', 'growth', True),
    ('The group attributes cash use partly to listing and expansion costs.', 'expansion', True),
    ('Cash showed expansion from FY2022 to FY2024.', 'expansion', False),
    ('Test whether capacity can support operations and growth from 5% to 8%.', 'growth', False),
    ('The group attributes expansion to costs.', 'expansion', False),
    ('The group attributes the result to growth in costs.', 'growth', False),
    ('The group attributes the result to expansion costs that rose.', 'rose', False),
    ('Assess whether collections can meet needs without relying on increases in billing.', 'increases', True),
    ('Test whether supply-related cost decreases will recur or whether cash can cover needs.', 'decreases', True),
    ('Test whether cost increases will recur in FY2025.', 'increases', False),
    ('Test whether reported cost increases will recur.', 'increases', False),
    ('Sales increases from 10 to 14.', 'increases', False),
    ('Assess whether demand increases in winter.', 'increases', False),
    ('Cash rose without relying on increases in revenue.', 'increases', False),
    ('Test whether cost increases will recur or whether sales rose.', 'rose', False),
])
def test_undated_decision_preconditions_keep_historical_predicates(clause, word, expected):
    from adaptive_document_agent.validation.direction_scope import nonhistorical_direction
    start = clause.index(word)
    assert nonhistorical_direction(clause, start, start + len(word)) is expected


@pytest.mark.parametrize('purpose', ['expansion needs', 'growth requirements'])
def test_prospective_capacity_question_preserves_separate_historical_checks(purpose):
    rows = observations('Available hours', split=False)
    question = f'Test whether staffing can cover operating and {purpose}.'
    slide = PresentationSlide(id='s', slide_type='analysis', title='Available hours', message=question)
    assert not ClaimValidator().validate_slide(slide, rows)
    slide.message += ' Available hours increased from FY2022 to FY2023.'
    assert any(e.offending_direction == 'increased' for e in ClaimValidator().validate_slide(slide, rows))
    slide.message = 'Available hours showed expansion from FY2022 to FY2023.'
    assert any(e.offending_direction == 'expansion' for e in ClaimValidator().validate_slide(slide, rows))


@pytest.mark.parametrize('metric', ['Cash and cash equivalents', 'Available volunteer hours'])
@pytest.mark.parametrize('split', [True, False])
def test_literal_direction_words_stay_inside_source_label_but_predicate_is_checked(metric, split):
    source_label = f'Net increase/(decrease) in {metric}'
    rows = observations(metric if split else source_label, split=split)
    retained = deepcopy(rows)
    slide = PresentationSlide(id='s', slide_type='analysis', title=source_label,
        message=f'{source_label} decreased from 146,942 in FY2022 to (187,427) in FY2023. '
                f'{source_label} was 9,500 in FY2021.')
    assert not ClaimValidator().validate_slide(slide, rows)
    slide.message = slide.message.replace('decreased from', 'increased from')
    issues = ClaimValidator().validate_slide(slide, rows)
    assert any(i.code == 'directional_contradiction' and i.offending_direction == 'increased' for i in issues)
    slide.message = f'{source_label} decreased through FY2023.'
    assert any(i.code == 'direction_scope_ambiguous' for i in ClaimValidator().validate_slide(slide, rows))
    assert rows == retained


def test_a_named_metric_does_not_hide_another_subjects_predicate():
    metric = 'Net increase/(decrease) in available volunteer hours'
    rows = observations(metric, split=False)
    slide = PresentationSlide(id='s', slide_type='analysis', title='Volunteer activity',
        message=f'{metric} was 9,500 in FY2021. '
                'Available volunteer hours increased from FY2022 to FY2023.')
    # A non-exact label must not erase the actual asserted increase.
    assert ClaimValidator().validate_slide(slide, rows)


def test_single_counterpoint_caption_does_not_assert_a_trend_for_the_other_series():
    metric = 'Volunteer hours'
    label = 'Net increase in volunteer registrations'
    rows = [_observation(metric, p, v, basis=b) for p, v, b in [
        ('FY2022', 30, 'FY'), ('FY2023', 40, 'FY'), ('9M2023', 20, '9M'), ('9M2024', 27, '9M')]]
    cell = _observation(label, '9M2024', 5, basis='9M')
    slide = PresentationSlide(id='s', slide_type='analysis', title=metric,
        message=f'{label} — 9M2024: 5 units. {metric} increased from FY2022 to FY2023.')
    assert ClaimValidator().validate_slide(slide, rows)
    assert not ClaimValidator().validate_slide(slide, [*rows, cell])
    slide.message = slide.message.replace('increased from', 'decreased from')
    assert any(e.offending_direction == 'decreased' for e in ClaimValidator().validate_slide(slide, [*rows, cell]))
