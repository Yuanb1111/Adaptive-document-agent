"""Cold-start failures must be corrected within their own source and review boundaries."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.decision_text_amendment import amend_linked_decision
from adaptive_document_agent.agent.introduction_audience import (
    IntroductionAudienceSelection, coalesce_identical_meanings,
)
from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft
from adaptive_document_agent.agent.report_localization import summary_reflow_footers
from adaptive_document_agent.agent.source_context_periods import mask_source_periods
from adaptive_document_agent.services.source_day_count import (
    literal_day_count_conventions, mask_day_count_conventions,
)
from tests.test_source_coverage import gateway


@pytest.mark.parametrize('sentence', [
    'Financing inflows in 2021 and 2022 included contributions.',
    'Attributes 2022 inventory and trade-payables increases to purchases.',
])
def test_source_owned_coordinated_years(sentence):
    proof = 'In 2021, owners contributed. In 2022, owners contributed again.'
    assert '2022' not in mask_source_periods(sentence, proof)
    assert '2022' in mask_source_periods(sentence, proof.replace('In 2022,', 'The amount was 2022 units,'))
    assert '2022' in mask_source_periods('The company invested in 2021 and 2022 units.', proof)
    assert '2022' in mask_source_periods('Attributes 2022 units to purchases.', proof)


def test_reverse_day_basis_keeps_each_window_and_measurement_separate():
    source = ('Days are calculated by multiplying by the number of days in the period. '
              'The number of days for the years ended December 31 is 365 days, and the number '
              'of days for the nine months ended September 30, 2024 is 270 days.')
    parameters = literal_day_count_conventions(source)
    annual = '365 days for the years ended December 31'
    interim = '270 days for the nine months ended September 30, 2024'
    assert parameters == {annual, interim}
    copy = f'Specifies {annual} and {interim}.'
    assert not any(c.isdigit() for c in mask_day_count_conventions(copy, parameters))
    for wrong in ('Reports a measured turnover of ' + annual, copy.replace('365', '360'),
                  copy.replace('270', '365'), copy.replace('September 30', 'September 29')):
        assert any(c.isdigit() for c in mask_day_count_conventions(wrong, parameters))
    assert not literal_day_count_conventions(source.split('. ', 1)[1])


@pytest.mark.parametrize('size', [470, 510])
def test_compact_decision_revalidates_both_field_and_composed_length(size):
    draft = DecisionDraft(title='Demand', points=[
        dict(heading=h, judgment='Growth depends on demand.', source_block_ids=['p'], exhibit_ids=['a'])
        for h in ('Business', 'Sales')])
    packet = dict(original_blocks={'p':dict(page=1, text='Repeat orders matter.')},
                  exhibits={'a':dict(title='Orders', pdf_pages=[1])})
    gw = gateway([dict(edit=dict(before='on demand', after='x' * size)),
                  dict(alternatives=['a' * 480, 'on repeat orders'])])
    gw.cache_enabled = False
    generate = gw.client.generate_text
    def stopped(*args, **kwargs):
        response = generate(*args, **kwargs)
        response.usage.finish_reason = 'stop'
        return response
    gw.client.generate_text = stopped
    fixed = amend_linked_decision(gw, draft, 0, [['Clarify demand']], packet)
    assert fixed.points[0].judgment == 'Growth depends on repeat orders.'
    assert fixed.points[0].source_block_ids == ['p'] and fixed.points[0].exhibit_ids == ['a']
    assert draft.points[0].judgment == 'Growth depends on demand.' and draft.points[1] == fixed.points[1]
    assert len(gw.client.calls) == 2
    assert 'Repeat orders matter.' in str(gw.client.calls[1])


def test_identical_claims_collapse_only_within_the_same_owner_before_review():
    claim = dict(meaning='Approval is conditional.')
    other = dict(**claim, source_quote='A different passage.')
    proposal = IntroductionAudienceSelection(decisions=[
        dict(part_id=p, include=True, reason='Explain applicable limits',
             required_meanings=[claim, claim, other, other]) for p in ('A', 'B')])
    compact = coalesce_identical_meanings(proposal, {'A': 'Approval needed.', 'B': 'Permit required.'})
    assert [len(d.required_meanings) for d in compact.decisions] == [3, 3]
    assert len(proposal.decisions[0].required_meanings) == 4


def test_reflow_subsets_are_sent_to_review_without_inventing_new_source_pages():
    page = SimpleNamespace(items=[SimpleNamespace(source_pages=[p]) for p in (11, 13, 14)])
    labels = set(summary_reflow_footers([page]))
    assert 'Source: Document disclosures (p. 11)' in labels
    assert 'Source: Document disclosures (p. 13)' in labels
    assert 'Source: Document disclosures (p. 13-14)' in labels
    assert 'Source: Document disclosures (p. 11, 14)' not in labels


def test_budget_ids_are_exact_even_when_two_long_identifiers_share_fragments():
    from adaptive_document_agent.agent.retained_budget_refinement import (
        RetainedPhysicalBudgetSelection, budget_references, bind_budget_references,
    )
    first, other = 'insight_task_dc149adc92de794f', 'insight_task_f2ce09be68f4afc5'
    context = dict(candidates=[dict(insight_id=i) for i in (first, other)],
                   required_insight_ids=[other], measured_chart_options=dict(
                       combinations_at_maximum=[dict(insight_ids=[other, first])]))
    refs = budget_references(context)
    assert context['required_insight_ids'] == ['F2']
    assert context['measured_chart_options']['combinations_at_maximum'][0]['insight_ids'] == ['F2', 'F1']
    def bind(ids):
        value = RetainedPhysicalBudgetSelection(decisions=[
            dict(insight_id=i, include=i == 'F2', reason='Scope and relevance') for i in ids])
        return bind_budget_references(value, refs).decisions
    assert [(d.insight_id, d.include) for d in bind(['F2', 'F1'])] == [(other, True), (first, False)]
    for ids in (['F1'], ['F1', 'F1'], ['F1', other], [first, 'insight_task_f2ce09be92de794f']):
        with pytest.raises(ValueError, match='exactly once'):
            bind(ids)


def test_final_wording_repairs_the_disputed_quantity_without_changing_proof():
    from adaptive_document_agent.agent.chart_driver_wording import repair_wording_quantities
    from tests.test_retained_description_revision import source_page
    page, source = source_page()
    page.source_context[0].description = 'Reports that 54% of orders arrived early.'
    old = page.model_dump()
    value = 'Reports that a larger share of orders arrived early.'
    mock = gateway([{'context-0': value}])
    revised = repair_wording_quantities(mock, page,
        [dict(index=0, unbound_quantity_in_description='54%')], [], source, None, 'Preserve the trend.')
    assert revised.source_context[0].description == value
    assert revised.source_context[0].proof_quotes == page.source_context[0].proof_quotes
    assert revised.source_context[1:] == page.source_context[1:]
    assert page.model_dump() == old and len(mock.client.calls) == 1
    with pytest.raises(ValueError, match='supported scope'):
        repair_wording_quantities(mock, page, [dict(index=0, invalid_scope=True)], [], source, None, 'Bad')
    assert len(mock.client.calls) == 1


def test_bounded_inventory_effort_preserves_explicit_policy_and_final_review():
    from tests.test_luna_reasoning_v140 import _settings, _policy
    def discovery(**changes):
        return _policy(_settings(**changes), stage='discovery', operation='ChunkDiscovery')['options']
    assert discovery() == {'reasoning_effort': 'low'}
    assert discovery(discovery_thinking='provider_default') == {}
    assert discovery(discovery_thinking='enabled') == {}
    assert discovery(simple_task_reasoning='provider_default') == {}
    assert discovery(base_url='https://proxy.example/v1') == {}
    assert _policy(operation='RetainedAnalysisReview')['options'] == {}


@pytest.mark.parametrize('change', [{}, {'row_id': 3}, {'table_id': 'b'}, {'period': '9M2025'},
                                    {'period': '5M2026'}, {'entity': 'other'}, {'raw_value': '41'},
                                    {'unit': 'days'}, {'unit_scale': 100}, {'anomaly_notes': ['conflict']}])
def test_direction_only_for_selected_comparable_source_cells(change):
    from adaptive_document_agent.agent.chart_series_context import companion_directions
    base = dict(id='a', table_id='t', row_id=2, metric_original='Component share', unit='percent',
                period='5M2024', value=42.6, raw_value='42.6', category_dimensions={}, dimensions={},
                entity='issuer', currency=None, unit_scale=1, anomaly_notes=[])
    rows = [SimpleNamespace(**base), SimpleNamespace(**{**base, 'id': 'b', 'period': '5M2025',
            'value': 39.5, 'raw_value': '39.5', **change})]
    result = SimpleNamespace(observations=rows)
    expected = [] if change else ['Component share decreased from 5M2024 to 5M2025.']
    assert companion_directions(result, ['b', 'a']) == expected
    assert not companion_directions(result, ['a'])


def test_chart_reporting_clause_keeps_subject_and_raw_wording():
    from adaptive_document_agent.agent.chart_publication import complete_attribution
    from adaptive_document_agent.agent.reported_source_context import QualifiedSourceCopy, qualified_source_statement
    text = 'For Orders, the source reports a change; attributes this to demand.'
    assert complete_attribution(text) == text.replace('; attributes', '; the source attributes')
    explicit = 'The company attributed this to demand.'
    item = QualifiedSourceCopy(scope='Orders', description=explicit, quote=dict(page=1, text=explicit))
    assert qualified_source_statement(item) == 'For Orders, the company attributed this to demand.'
    assert item.description == explicit


@pytest.mark.parametrize('change', [{}, {'currency':'USD'}, {'unit_scale':1}, {'row_id':5},
                                    {'period':'9M2025'}, {'raw_value':'(35)'}])
def test_negative_cash_companions_keep_the_sign_currency_scale_and_duration(change):
    from adaptive_document_agent.agent.chart_series_context import companion_directions
    base = dict(id='a', table_id='t', row_id=2, metric_original='Cash movement', unit='currency',
                period='6M2024', value=-40000, raw_value='(40)', category_dimensions={}, dimensions={},
                entity='issuer', currency='RMB', raw_unit='RMB thousand', unit_family='currency',
                unit_scale=1000, anomaly_notes=[])
    rows = [SimpleNamespace(**base), SimpleNamespace(**{**base, 'id':'b', 'period':'6M2025',
            'value':-30000, 'raw_value':'(30)', **change})]
    expected = [] if change else ['Cash movement became less negative from 6M2024 to 6M2025.']
    assert companion_directions(SimpleNamespace(observations=rows), ['b','a']) == expected


@pytest.mark.parametrize('fault', [None, 'gap', 'unplotted', 'amount', 'scale', 'row', 'missing', 'duplicate'])
def test_annual_directions_preserve_each_signed_interval_without_joining_unlike_cells(fault):
    from adaptive_document_agent.agent.chart_exhibit_evidence import annual_directions
    template = dict(table_id='chart', row_id=0, metric_original='Cash movement', unit='currency',
        category_dimensions={}, dimensions={}, entity='issuer', currency='RMB', raw_unit='RMB thousand',
        unit_family='currency', unit_scale=1000, anomaly_notes=[], validation_status='valid')
    rows = [SimpleNamespace(**template, id=str(i), period=f'FY{2021+i}', value=-1000*v, raw_value=f'({v})')
            for i,v in enumerate([20, 25, 15])]
    chart = SimpleNamespace(observation_ids=['0','1','2'])
    if fault == 'gap':
        rows[2].period = 'FY2025'
    elif fault == 'unplotted':
        chart.observation_ids.pop()
    elif fault == 'amount':
        rows[1].raw_value = '(15)'
    elif fault == 'scale':
        rows[2].unit_scale = 1
    elif fault == 'row':
        rows[1].row_id = 2
    elif fault == 'missing':
        rows.pop()
    elif fault == 'duplicate':
        rows[1].period = rows[0].period
    answer = annual_directions(SimpleNamespace(observations=rows[::-1]), {'0','1','2'}, chart)
    assert answer == ('' if fault else 'Cash movement became more negative from FY2021 to FY2022. '
                      'Cash movement became less negative from FY2022 to FY2023.')


def test_late_review_requires_distinct_grounded_objections_for_every_reopened_point():
    from adaptive_document_agent.agent.linked_decision_brief import _new_source_objections
    blocks = dict.fromkeys(('p2_b1', 'p3_b2', 'p3_b3'))
    feedback = {0: ['Check assumptions in p2_b1.'], 1: ['Explain the rate in p3_b2 and p3_b3.']}
    history = {i: [['Earlier source concern'], issue] for i, issue in feedback.items()}
    assert _new_source_objections(feedback, history, blocks)
    assert not _new_source_objections(feedback, history, {'p2_b1', 'p3_b2'})
    assert not _new_source_objections({0: ['No source.']}, history, blocks)
    history[1].insert(0, feedback[1])
    assert not _new_source_objections(feedback, history, blocks)


@pytest.mark.parametrize('max_pages,minimum,expected', [(3, 2, True), (2, 2, False), (3, 3, False)])
def test_physical_budget_preserves_reviewed_links_only_when_they_fit(max_pages, minimum, expected):
    from adaptive_document_agent.agent.retained_budget_refinement import preserve_brief_links, budget_references
    rows = [dict(insight_id=key, physical_slide_numbers=numbers, native_chart_slide_numbers=numbers[:1])
            for key, numbers in [('first', [1, 2]), ('other', [3]), ('required', [4])]]
    slides = [SimpleNamespace(id='slide-' + r['insight_id'], insight_ids=[r['insight_id']], chart_ids=['c'])
              for r in rows]
    brief = SimpleNamespace(items=[SimpleNamespace(analysis_slide_ids=['slide-first'])])
    context = dict(candidates=rows, minimum_feasible_chart_pages=minimum, required_insight_ids=['required'],
                   measured_chart_options={'combinations_at_maximum': []})
    linked = preserve_brief_links(context, slides, brief, [(set(range(1, 5)), max_pages)], ['required'], 0)
    assert linked == ({'first'} if expected else set())
    budget_references(context)
    assert context['required_insight_ids'] == (['F1', 'F3'] if expected else ['F3'])
    if expected:
        assert context['measured_chart_options']['combinations_at_maximum'] == [
            dict(insight_ids=['F1', 'F3'], physical_analysis_pages=3)]
