"""A repeated display fact is a complete, local assertion, never a bag of approved numbers."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.exhibit_restatements import bind_display_copy, exhibit_assurance


def row(**changes):
    return dict(dict(metric='Inventory', period='2023-09-30', raw='(52)', unit='currency',
                     currency='EUR', scale=1000, amount_literal='(EUR 52 thousand)', assurance='unaudited',
                     dimensions={'section': 'Trade'}, pages=[7]), **changes)


def bind(text, rows=None, **kw):
    return bind_display_copy({'qualification':text}, [row()] if rows is None else rows, **kw)


@pytest.mark.parametrize('wording', [
    'The September 30, 2023 inventory figure is unaudited; verify demand.',
    'Inventory depends on the channel; the 30 September 2023 balance is unaudited and excludes returns.',
    'Inventory as of 2023-09-30 was unaudited.',
    'The figures for 2023-09-30 are unaudited.',
    'The Sep. 30, 2023 figure is unaudited.',
    '截至2023年9月30日的数据未经审计。',
    '截至2023年9月30日的數據未經審計。',
])
def test_restatement_preserves_all_authored_words_and_prints_assurance_once(wording):
    compiled=bind(wording)
    assert compiled.problems==[]
    assert compiled.message(wording)==wording
    assert compiled.evidence[0]['field']=='qualification'


@pytest.mark.parametrize('text',[
    'The September 30, 2023 inventory figure is audited.',
    'The September 29, 2023 inventory figure is unaudited.',
    'The September 30, 2023 receivables figure is unaudited.',
    'Cash is sufficient; the September 30, 2023 balance is unaudited.',
    'The acquisition closed on September 30, 2023.',
    'The inventory forecast for 2023-09-30 is unaudited.',
    'The September 30, 2023 figure is not audited.',
    'The September 30, 2023 figure is unaudited and excludes 52 new contracts.',
    'The 2023-09-30 figure is unaudited. The 2023-09-30 figure is audited.',
    'If the 2023-09-30 figure is unaudited, verify the methodology.',
    'The 2023-09-30 figure is unaudited only in one division.',
    'Inventory as of 2023-09-30 was EUR 52 thousand.',
    'Inventory as of 2023-09-30 was (USD 52 thousand).',
    'Inventory as of 2023-09-30 was (EUR 52 million).',
    'Inventory as of 2023-09-30 was (EUR 53 thousand).',
    'Revenue as of 2023-09-30 was (EUR 52 thousand).',
    'Inventory as of 2023-09-30 was (EUR 52 thousand). Demand will rise 52%.',
    '截至2023年9月30日的数据已经审计。',
    'The latest balance is audited.',
])
def test_unowned_claims_remain_errors(text):
    compiled=bind(text)
    assert compiled.problems and 'qualification' in compiled.problems[0]
    with pytest.raises(ValueError):
        compiled.message(text)


def test_repeated_typed_value_keeps_the_generated_assurance_and_proof():
    original='Inventory as of 30 September 2023 was (EUR 52 thousand).'
    compiled=bind(original)
    assert compiled.message(original)==original+' The figures for 2023-09-30 are unaudited.'
    assert compiled.evidence[0]['kind']=='value' and compiled.evidence[0]['pages']==[7]


def test_year_and_interim_cannot_lend_a_date_or_change_the_other_label():
    a=row(period='FY2023',assurance='audited')
    b=row(period='9M2023')
    assert bind('The 2023-09-30 balance is unaudited.', [a,b]).problems
    assert bind('The 9M2023 balance is audited.',[a,b]).problems
    assert bind('The 9M2023 balance is unaudited.',[a,b]).captions==('The figures for FY2023 are audited.',)
    assert bind('The FY2023 balance is audited.',[a,b]).captions==('The figures for 9M2023 are unaudited.',)
    assert bind('The latest balance is unaudited.',[a,b]).problems


@pytest.mark.parametrize('rows',[
    [row(pages=[])], [row(assurance='unknown')], [row(),row(assurance='unknown')],
    [row(),row(period='30 September 2023',assurance='audited')], [row(),row(metric='Cash')],
    [row(),row(entity='Subsidiary')], [row(),row(categories={'country':'UK'})],
])
def test_ambiguous_or_missing_proof_does_not_authorize_an_unnamed_balance(rows):
    assert bind('The 2023-09-30 figure is unaudited.',rows).problems


def test_period_specific_dedup_keeps_other_captions_and_does_not_mutate_input():
    rows=[row(),row(period='2024-09-30'),row(period='2022-09-30',assurance='audited')]
    before=deepcopy(rows)
    text='The September 30, 2023 inventory figure is unaudited.'
    compiled=bind(text,rows)
    assert compiled.captions==(exhibit_assurance(rows[1:]),)
    assert rows==before
    assert not bind('The latest balance is unaudited.',rows).problems
    assert bind('The latest balance is unaudited.',rows,comparison='A separate interim window.').problems


def test_exact_fixed_captions_only_and_fields_are_checked_independently():
    rate='The calculated rate for inventory was 10% from FY2021 to FY2022.'
    secondary='Inventory was 20 units in 6M2022.'
    parts=dict(judgment='Check the channels. '+rate, qualification=secondary)
    bound=bind_display_copy(parts,[row()],secondary,rate)
    assert len(bound.evidence)==2 and bound.captions==(exhibit_assurance([row()]),)
    parts['qualification']+=' Additional sales rose 10%.'
    failed=bind_display_copy(parts,[row()],secondary,rate)
    assert 'qualification' in failed.problems[0]
    assert bind('A competitor: '+rate,rate=rate).problems
    assert bind(rate.replace('10%','12%'),rate=rate).problems


@pytest.mark.parametrize('day,expected', [
    ('2023年9月30日', True), ('2023年09月30日', True), ('2023年9月31日', False),
    ('2022年9月30日', False), ('2023年9月29日', False),
])
def test_chinese_restatements_agree_with_numeric_page_validator(day,expected):
    from adaptive_document_agent.agent.presentation_insight_recovery import _numeric_support
    from tests.test_mixed_period_claim_validation import _sample_revenue_mixed_observations
    obs = _sample_revenue_mixed_observations()[0].model_copy(
        update={'period':'2023-09-30', 'audited_status':'unaudited'})
    text=f'截至{day}的数据未经审计。'
    assert (not bind(text).problems)==expected
    assert _numeric_support(text,[obs])==expected
