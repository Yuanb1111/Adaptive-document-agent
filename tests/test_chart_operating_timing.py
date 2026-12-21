"""A cause's disclosed timing cannot create new reporting coordinates."""

from copy import deepcopy

import pytest

from adaptive_document_agent.agent.chart_decision_context import SourceDriver, bind_source_drivers
from adaptive_document_agent.agent.chart_driver_periods import CONTEXT, check_driver_period
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.reported_source_context import qualified_source_statement, reported_source_components
from adaptive_document_agent.models.executive_brief import BriefQuote


DATE = '2021-09-30'
BASE = '2020-12-31'
SCOPE = f'{BASE} to {DATE}'
ALLOWED = dict(single_periods=[BASE, DATE], comparisons=[SCOPE], context_only=CONTEXT)
PROOF = ('Our inventory fell from USD 8.7 million as of December 31, 2020 to USD 6.3 million '
         'as of September 30, 2021, primarily due to lower deliveries from warehouses in the '
         'third quarter of the year, reflecting the seasonal cycle.')
CLAIM = ('Management attributed the inventory balance to lower warehouse deliveries in the '
         'third quarter of the year, reflecting the seasonal cycle.')


def bind(text=CLAIM, proof=PROOF, scope=DATE):
    source = ExhibitPassages([dict(page=8, text=proof)])
    row = SourceDriver(scope=scope, description=text, passages=['p8.1'])
    saved = deepcopy(ALLOWED)
    item, = bind_source_drivers([row], source, options=ALLOWED)
    assert ALLOWED == saved
    assert item.scope == scope and item.description == text
    assert item.quote.text == proof and item.quote.page == 8
    return item


@pytest.mark.parametrize('scope', [DATE, SCOPE])
def test_same_sentence_supports_cause_without_promoting_quarter_to_scope(scope):
    item = bind(scope=scope)
    statement = qualified_source_statement(item)
    feedback = []
    _, parts = reported_source_components('Check delivery terms. ' + statement,
        item.proof_quotes, periods=[BASE, DATE], declared=[item], binding_feedback=feedback)
    assert parts and not feedback


def test_source_half_can_describe_orders_without_becoming_a_half_year_result():
    bind('The issuer linked capacity to reduced orders in the first half of the year.',
         'Capacity as of September 30, 2021 decreased because of reduced orders in the first half of the year.')


@pytest.mark.parametrize('scope', ['FY2022', '9M2022', '2022'])
def test_only_an_exactly_disclosed_flow_label_can_anchor_the_reason(scope):
    driver = SourceDriver(scope=scope, description='Attributes costs to higher demand during the second quarter.',
                          passages=['p3.1'])
    source = ExhibitPassages([dict(page=3, text=f'Costs in {scope} rose due to higher demand during the second quarter.')])
    bound, = bind_source_drivers([driver], source, options=dict(single_periods=[scope],
                                  comparisons=[], context_only=CONTEXT))
    assert bound.scope == scope


def test_chinese_date_and_causal_timing_remain_literal():
    bind('公司将存货减少归因于上半年到货减少。', '截至2021年9月30日存货减少，主要由于上半年到货减少。')


@pytest.mark.parametrize('text', [
    CLAIM.replace('third quarter', 'first quarter'),
    CLAIM.replace('lower', 'higher'),
    CLAIM.replace('deliveries', 'prices'),
    CLAIM.replace('inventory', 'borrowings'),
    CLAIM.replace('lower', 'not lower'),
    CLAIM.replace('third quarter', 'third quarter versus the first quarter'),
    CLAIM.replace('of the year', 'of last year'),
    CLAIM.replace('of the year', 'of the year through October'),
    CLAIM.replace('of the year', 'of the year to date'),
    CLAIM.replace('lower warehouse deliveries', 'lower warehouses from deliveries'),
    CLAIM.replace('lower warehouse deliveries', 'lower deliveries to warehouses'),
    CLAIM.replace('lower warehouse deliveries', 'lower warehouse deliveries by 10%'),
    'The inventory balance increased due to lower warehouse deliveries in the third quarter of the year.',
    CLAIM.replace('of the year', 'of the previous year'),
    CLAIM.replace('of the year', 'of 2020'),
    CLAIM.replace('of the year', 'of the year compared with an earlier period'),
    CLAIM + ' This is up year-on-year.',
    CLAIM + ' The margin rose in Q12021.',
    'Inventory rose in the third quarter due to lower warehouse deliveries.',
    'Management attributed third-quarter inventory to lower warehouse deliveries.',
    'Management attributed the inventory balance to lower warehouse deliveries for the third quarter.',
    'Management attributed the inventory balance to lower warehouse deliveries in the third quarter ended.',
    'Management attributed the inventory balance to lower warehouse deliveries in the third quarter of a different year.',
])
def test_never_exempt_unproved_activity_direction_date_or_comparison(text):
    with pytest.raises(ValueError, match='driver description'):
        bind(text)


@pytest.mark.parametrize('proof', [
    PROOF.replace('September 30, 2021', 'September 30, 2022'),
    PROOF.replace('September 30, 2021', 'September 29, 2021'),
    PROOF.replace('third quarter', 'fourth quarter'),
    PROOF.replace('inventory', 'debt'),
    PROOF.replace('due to', 'and'),
    PROOF.replace('primarily due to', 'while costs rose due to'),
    PROOF.replace('primarily due to', 'despite higher sales. Costs rose due to'),
    PROOF.replace('due to lower', 'due to higher'),
    PROOF.replace('of the year', 'of the previous year'),
    'Inventory was measured on September 30, 2021. Inventory fell due to lower warehouse deliveries in the third quarter of the year.',
])
def test_source_must_bind_date_and_cause_together(proof):
    with pytest.raises(ValueError, match='Unbound timing'):
        bind(proof=proof)


@pytest.mark.parametrize('scope', [BASE, CONTEXT, '2021-06-30', DATE + ' to ' + BASE])
def test_never_use_an_earlier_endpoint_context_only_or_a_new_pair(scope):
    with pytest.raises(ValueError):
        bind(scope=scope)


def test_different_pages_unreferenced_or_modified_quotations_cannot_be_joined():
    clauses = ['Inventory as of September 30, 2021 fell.',
               'Inventory fell due to lower warehouse deliveries in the third quarter of the year.', PROOF]
    source = ExhibitPassages([dict(page=i, text=clause) for i, clause in enumerate(clauses, 1)])
    driver = SourceDriver(scope=DATE, description=CLAIM, passages=['p1.1', 'p2.1'])
    with pytest.raises(ValueError, match='Unbound timing'):
        bind_source_drivers([driver], source, options=ALLOWED)
    with pytest.raises(ValueError, match='Unbound timing'):
        check_driver_period(driver, ALLOWED, quotes=[BriefQuote(page=2, text=PROOF)], pages=source.pages)
    with pytest.raises(ValueError, match='Unbound timing'):
        bind_source_drivers([driver.model_copy(update={'passages':['p3.1']})], source, pages={}, options=ALLOWED)
    with pytest.raises(ValueError, match='passage IDs'):
        bind_source_drivers([driver.model_copy(update={'passages':['p9.1']})], source, options=ALLOWED)


def test_chinese_movement_alone_is_not_subject_evidence():
    with pytest.raises(ValueError, match='Unbound timing'):
        bind('公司将借款减少归因于上半年到货减少。', '截至2021年9月30日存货减少，主要由于上半年到货减少。')


def test_another_measurement_cannot_supply_a_bare_year():
    source = ExhibitPassages([dict(page=3, text='Costs rose by 2020 units due to higher demand during the first quarter.')])
    row = SourceDriver(scope='2020', description='Attributes costs to higher demand during the first quarter.',
                       passages=['p3.1'])
    with pytest.raises(ValueError, match='Unbound timing'):
        bind_source_drivers([row], source, options=dict(single_periods=['2020'], comparisons=[], context_only=CONTEXT))
