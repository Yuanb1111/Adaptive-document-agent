import pytest

from adaptive_document_agent.services.source_day_count import (
    literal_day_count_conventions, mask_day_count_conventions,
)
from adaptive_document_agent.agent.retained_page_sources import RetainedPage, page_bindings
from adaptive_document_agent.agent import retained_analysis as retained
from tests.test_retained_analysis_v216 import _linked_result

DEFINITION = ('The ratio is calculated by dividing the average balance by revenue, then multiplying '
              'by the number of days in that period (i.e., 360 days for a given year and '
              '180 days for a six-month period).')
COPY = 'The source uses 360 days for a given year and 180 days for a six-month period in this calculation.'


@pytest.mark.parametrize('basis', ['conventions for annual and six-month periods', 'annual and six-month conventions'])
def test_annual_and_interim_conventions_require_one_unambiguous_literal_definition(basis):
    from adaptive_document_agent.services.source_day_count import expand_day_count_basis
    from adaptive_document_agent.models.executive_brief import BriefQuote
    source = BriefQuote(page=1, text=DEFINITION)
    copy = 'Describes the day count with distinct ' + basis + '.'
    expanded = expand_day_count_basis(copy, [source])
    assert 'conventions that use 360 days for a given year and 180 days for a six-month period.' in expanded
    assert '180' not in mask_day_count_conventions(expanded, literal_day_count_conventions(DEFINITION))
    assert expand_day_count_basis(copy, []) == copy
    assert expand_day_count_basis(copy, [source, BriefQuote(page=2, text=DEFINITION.replace('360', '365'))]) == copy
    for other in (copy.replace('six-', 'five-'), copy.replace('day count', 'reported balance')):
        assert expand_day_count_basis(other, [source]) == other
    for foreign in (DEFINITION.replace(' and ', ' or '), DEFINITION.replace('six-month', 'five-month')):
        assert expand_day_count_basis(copy, [BriefQuote(page=1, text=foreign)]) == copy


def test_duration_adjustment_keeps_only_the_matched_numerator_and_denominator_convention():
    from adaptive_document_agent.services.source_day_count import expand_day_count_basis
    from adaptive_document_agent.models.executive_brief import BriefQuote
    copy = ('Uses the arithmetic mean of opening and ending receivables divided by revenue for '
            'the corresponding period, then adjusted for that period’s duration.')
    source = ('Divide the arithmetic mean of the opening and ending balance of receivables by revenue '
              'for the corresponding period and then multiplying by the number of days in that period '
              '(i.e., 360 days for a given year and 180 days for a six-month period).')
    def expand(*sources):
        return expand_day_count_basis(copy, [BriefQuote(page=1, text=s) for s in sources])
    assert '360 days for a given year and 180 days for a six-month period' in expand(source)
    assert expand(source.replace('receivables','inventory')) == copy
    assert expand(source.replace('by revenue','by cost')) == copy
    assert expand(source, source.replace('360','365')) == copy


def test_literal_parameters_preserve_values_and_do_not_expand_measurements():
    phrases = literal_day_count_conventions(DEFINITION)
    assert phrases == {'360 days for a given year', '180 days for a six-month period'}
    assert '360' not in mask_day_count_conventions(COPY, phrases)
    assert '180' not in mask_day_count_conventions(COPY, phrases)
    assert not literal_day_count_conventions('The measured turnover was 360 days for a given year.')
    assert not literal_day_count_conventions('The calculated balance was RMB360 thousand.')
    assert mask_day_count_conventions('The balance was 360.', phrases) == 'The balance was 360.'


@pytest.mark.parametrize('mutation', [None, 'missing_quote', 'changed_value', 'unrelated_amount', 'not_method'])
def test_page_accepts_only_exact_quoted_method_parameters(mutation):
    result = _linked_result()
    result.document.pages[0].text += '\n' + DEFINITION
    context = retained.selection_context(result, source_authoring=True)
    insight, primary, _ = next(iter(retained.findings(result, allow_new_copy=True).values()))
    text = COPY
    if mutation == 'changed_value':
        text = text.replace('360', '365')
    elif mutation == 'unrelated_amount':
        text += ' The balance was RMB360 thousand.'
    elif mutation == 'not_method':
        text = 'The observed balance was 360.'
    page = RetainedPage(title='Revenue', message=text,
        context_evidence=[] if mutation == 'missing_quote' else [dict(page=234, text=DEFINITION)])
    if mutation:
        with pytest.raises(ValueError, match='outside its bound evidence'):
            page_bindings(page, insight, primary, context, result)
    else:
        assert page_bindings(page, insight, primary, context, result)[2] == primary


def test_compiled_plan_rechecks_definition_parameters_without_licensing_another_value():
    from copy import deepcopy
    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
    from tests.test_retained_analysis_v216 import gateway
    result = _linked_result()
    result.document.pages[0].text += '\n' + DEFINITION
    result.document.pages[0].text_blocks = [dict(lines=[dict(text='Source table')])]
    original = deepcopy(result.observations)
    iid = result.insights[0].id
    response = dict(decisions=[dict(insight_id=iid, decision='include', reason='Source method.',
        page=dict(title='Revenue', message=COPY, companion_ids=[],
                  context_evidence=[dict(page=234, text=DEFINITION)]))], ordered_insight_ids=[iid])
    retained.select_retained_analysis(gateway([response, dict(accepted=True,
        reason='Synthetic independent source review.')]), result)
    result.presentation_plan = retained.compile_retained_analysis(result)
    PresentationPlanValidator().validate(result.presentation_plan, result)
    assert result.observations == original
    slide = next(s for s in result.presentation_plan.slides if s.slide_type == 'analysis')
    slide.message = slide.message.replace('360', '365')
    with pytest.raises(ValueError, match='unsupported numeric claims'):
        PresentationPlanValidator().validate(result.presentation_plan, result)
    from adaptive_document_agent.validation.narrative_plan_validator import validate_narrative_plan
    result.presentation_plan.themes[0].rationale = slide.message
    assert any('365' in error and 'unsupported numeric claims' in error
               for error in validate_narrative_plan(result.presentation_plan, result))


@pytest.mark.parametrize('mutation',[None,'other_proof','wrong_value','wrong_period','measured_days'])
def test_declared_source_method_uses_only_its_own_exact_day_count_parameters(mutation):
    result=_linked_result()
    other_proof='The source discusses the calculation method without stating its parameters.'
    result.document.pages[0].text+='\n'+DEFINITION+'\n'+other_proof
    context=retained.selection_context(result,source_authoring=True)
    insight,primary,_=next(iter(retained.findings(result,allow_new_copy=True).values()))
    description='Describes the calculation as using 360 days for a given year and 180 days for a six-month period.'
    if mutation=='wrong_value':
        description=description.replace('360','365')
    elif mutation=='wrong_period':
        description=description.replace('360 days for a given year','360 days for a six-month period')
    elif mutation=='measured_days':
        description='Reports a measured turnover of 360 days for a given year.'
    page=RetainedPage(title='Revenue',message='The company reports revenue.',
        context_evidence=[dict(page=234,text=DEFINITION)] if mutation=='other_proof' else [],
        source_context=[dict(scope='the reported method',description=description,
            quote=dict(page=234,text=other_proof if mutation=='other_proof' else DEFINITION))])
    if mutation:
        with pytest.raises(ValueError,match='source_context must be'):
            page_bindings(page,insight,primary,context,result,with_source_context=True)
    else:
        _,_,ids,reported=page_bindings(page,insight,primary,context,result,with_source_context=True)
        assert ids==primary and '360 days for a given year' in reported[0]
        assert '180 days for a six-month period' in reported[0]
