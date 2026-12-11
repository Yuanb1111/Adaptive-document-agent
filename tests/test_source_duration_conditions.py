"""Equivalent source boundary notation never changes comparator, count or unit."""
import pytest

from adaptive_document_agent.services.source_duration_conditions import mask_worded_duration_conditions
from adaptive_document_agent.agent.reported_source_context import (
    QualifiedSourceCopy,reported_source_components,qualified_source_statement)
from adaptive_document_agent.models.executive_brief import BriefQuote


@pytest.mark.parametrize('replacement,accepted', [
    (None, True), (('early', 'late'), False), (('one-year', 'two-year'), False),
    (('existing', 'new'), False), (('2020', '2021'), False),
])
def test_attributed_timing_needs_whole_owned_sentence(replacement, accepted):
    sentence = 'The plan announced in early 2022 to waive one-year fees applied to existing clients by the end of 2020.'
    proof = BriefQuote(page=1, text='Prior disclosure. ' + sentence)
    words = sentence.replace(*replacement) if replacement else sentence
    item = QualifiedSourceCopy(scope='Fee policy', description='states that ' + words, quote=proof)
    statement = qualified_source_statement(item)
    _, checked = reported_source_components('Test demand. ' + statement, [proof], declared=[item])
    assert bool(checked) is accepted
    for extra in [' Costs were 23%.', ' Volume was 12 units.']:
        changed = item.model_copy(update={'description': item.description + extra})
        assert not reported_source_components(qualified_source_statement(changed), [proof], declared=[changed])[1]


@pytest.mark.parametrize('wording',[
    'more than two years','more-than-two-years','older-than-two-year','over-two-year',
])
def test_equivalent_gt_boundary_spelling_retains_source_proof(wording):
    proof='Management assessed cases with an age of more than 2 years.'
    item=QualifiedSourceCopy(scope='the cases discussion',
        description='describes management’s assessment of the '+wording+' category',quote=BriefQuote(page=1,text=proof))
    statement=qualified_source_statement(item)
    _,parts=reported_source_components('The source reports levels. '+statement,[item.quote],declared=[item])
    assert parts==[statement] and item.quote.text==proof


@pytest.mark.parametrize('proof,copy,accepted',[
    ('more than 2 years','over-two-year',True),
    ('at least 2 years','over-two-year',False),
    ('less than 2 years','under-two-year',True),
    ('at most 2 years','under-two-year',False),
    ('no more than 2 years','not-more-than-two-years',True),
    ('no more than 2 years','more-than-two-years',False),
    ('at least 2 years','no-less-than-two-year',True),
    ('more than 2 months','more-than-two-years',False),
    ('more than 3 years','more-than-two-years',False),
    ('more than 2 years','not-older-than-two-years',False),
    ('within 1 year','within-one-year',True),
    ('within 1 year','within-two-years',False),
    ('over -2 years','over-two-years',False),
])
def test_operator_count_unit_and_negation_are_exact(proof,copy,accepted):
    masked=mask_worded_duration_conditions('The '+copy+' category.',proof)
    assert (copy not in masked)==accepted


def test_boundary_mask_does_not_authorize_a_measured_duration_or_numeric_copy():
    proof='Cases with an age of more than 2 years were assessed.'
    for text in ['The duration increased by two years.','The boundary is more than 2 years.']:
        assert mask_worded_duration_conditions(text,proof)==text


@pytest.mark.parametrize('changed,accepted', [
    ('with our customers', True), ('with customers', True), ('with suppliers', False),
    ('with domestic customers', False),
])
def test_contract_range_is_owned_by_one_complete_statement(changed, accepted):
    from adaptive_document_agent.services.source_duration_conditions import mask_literal_term_ranges
    source = 'The payment period with our customers is generally 15 to 45 days.'
    quote = BriefQuote(page=1, text=source)
    words = 'States that ' + source.replace('with our customers', changed).lower()
    assert ('15' not in mask_literal_term_ranges(words, [quote])) == accepted
    for altered in [words.replace('generally ', ''), words.replace('45', '40'),
                    words.replace('days', 'weeks'), words.replace('days.', 'days unless extended.')]:
        assert mask_literal_term_ranges(altered, [quote]) == altered
    assert mask_literal_term_ranges(words, []) == words
    assert '75' in mask_literal_term_ranges(words + ' Revenue was 75.', [quote])
    conditional = BriefQuote(page=1, text=source[:-1] + ' if approved.')
    assert mask_literal_term_ranges(words, [conditional]) == words


def test_temporal_bands_and_opening_windows_keep_their_own_source():
    from adaptive_document_agent.agent.source_context_periods import mask_source_periods
    proof = 'Applications aged between one to two years were assessed in the first five months of 2025.'
    label = 'Applications aged one to two years'
    assert 'two' not in mask_worded_duration_conditions(label, proof)
    wrong = 'Applications aged one to three years'
    assert mask_worded_duration_conditions(wrong, proof) == wrong
    assert 'five' not in mask_source_periods('during the first five months of 2025', proof)
    assert 'five' in mask_source_periods('during the first five months of 2024', proof)


def test_named_mixed_unit_term_binds_only_the_complete_disclosed_modifier():
    from adaptive_document_agent.services.source_duration_conditions import mask_literal_term_ranges
    term = 'with a maturity profile ranging from two weeks to four months'
    original = 'The deposits carried interest of 3.2%, ' + term + '.'
    quote = BriefQuote(page=1, text=original)
    copy = 'Reports that the deposits carried interest of 3.2%, ' + term + '.'
    masked = mask_literal_term_ranges(copy, [quote])
    assert '3.2%' in masked and 'two weeks' not in masked and 'four months' not in masked
    for change in (term.replace('weeks', 'months'), term.replace('four', 'six'),
                   term.replace('maturity profile', 'payment terms')):
        assert mask_literal_term_ranges(change, [quote]) == change
    conditional = BriefQuote(page=1, text=original[:-1] + ' only if renewed.')
    assert mask_literal_term_ranges(copy, [conditional]) == copy
    assert mask_literal_term_ranges(copy, []) == copy


def test_attributive_age_band_requires_same_source_population_boundaries_and_unit():
    proof = 'We assessed applications aged between one and two years.'
    assert mask_worded_duration_conditions('one-to-two-year applications', proof) == 'applications'
    for phrase in ('one-to-two-year loans', 'one-to-two-month applications', 'two-to-one-year applications',
                   'one-to-three-year applications', '1-to-2-year applications'):
        assert mask_worded_duration_conditions(phrase, proof) == phrase


@pytest.mark.parametrize('subject,window,accepted', [
    ('applications', 'one to two years', True),
    ('loans', 'one to two years', False),
    ('applications', 'three to four years', False),
    ('loans', 'three to four years', True),
    ('loans', 'three to four months', False),
])
def test_age_range_must_belong_to_its_cited_population(subject, window, accepted):
    quote = BriefQuote(page=1, text='We assessed applications aged between one and two years '
                      'and loans aged between 3 and 4 years.')
    item = QualifiedSourceCopy(scope='Assessment', quote=quote,
        description=f'Reports that {subject} aged {window} were assessed.')
    statement = qualified_source_statement(item)
    _, parts = reported_source_components('Review the evidence. ' + statement, [quote], declared=[item])
    assert (statement in parts) == accepted
