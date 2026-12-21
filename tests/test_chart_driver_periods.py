"""An exhibit writer must select periods from its own frozen source series."""
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_decision_context import (
    SourceDriver, ChartDecisionContext, bind_source_drivers,
)
from adaptive_document_agent.agent.chart_driver_periods import (
    CONTEXT, check_driver_period, choices, driver_periods, scoped_copy_schema, unbound_comparison,
)
from adaptive_document_agent.agent.chart_interpretation import ExhibitCopy, write_selected_exhibits
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.models import Observation, SourceEvidence
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from tests.test_exhibit_evidence_budget import strict_gateway


def point(label, **changes):
    return Observation(**dict(dict(id=label, period=label, metric_original='Orders', unit='count',
        raw_value='42', value=42, confidence=.95, evidence=[SourceEvidence(
            page=4, text='42', extraction_method='digital_table',confidence=.9)]), **changes))


def options(rows, more=(), extras=()):
    result=SimpleNamespace(document=SimpleNamespace(pages=[]),observations=[*rows,*more,*extras])
    return driver_periods(result, [o.id for o in rows], [o.id for o in more])


def driver(scope, text='Attributes orders to seasonal demand.'):
    return dict(scope=scope,description=text,passages=['p4.1'])


def page(scope):
    return dict(judgment='Verify order fulfillment.',qualification='Demand may be seasonal.',
                passages=['p4.1'],drivers=[driver(scope)])


def test_unpaired_interim_never_borrows_a_year_from_an_annual_or_another_finding():
    annual=[point('FY2018'),point('FY2019')]
    current=point('7M2020',period_end='2020-07-31')
    earlier=point('7M2019',period_end='2019-07-31')
    frozen=options(annual,[current],[earlier])
    assert frozen['comparisons']==['FY2018 to FY2019']
    assert frozen['standalone_only']==['7M2020']
    assert '7M2019' not in choices(frozen)
    assert options(annual,[current,earlier])['comparisons']==['7M2019 to 7M2020','FY2018 to FY2019']
    assert options([earlier],[current])['comparisons']==[]


@pytest.mark.parametrize('change', [
    dict(period_end='2020-11-30'), dict(period_end=None), dict(entity='different'),
    dict(unit_scale=1000), dict(currency='CHF'), dict(unit='weeks'), dict(metric_original='Bookings'),
    dict(category_dimensions={'region':'west'}), dict(dimensions={'section':'different'}),
    dict(dimensions={'restatement':'restated'}), dict(period_basis='3M'),
    dict(validation_status='ambiguous'),
    dict(value=None),dict(anomaly_notes=['column uncertain']),dict(evidence=[]),
])
def test_noncomparable_inputs_never_grant_a_pair(change):
    prior = point('7M2019',period_end='2019-07-31')
    current = point('7M2020',period_end='2020-07-31').model_copy(update=change)
    assert not options([prior,current])['comparisons']


def test_exact_periods_and_no_implicit_dates_or_ambiguous_cells():
    initial=point('2018-11-30',period_type='point_in_time')
    latest=point('2019-11-30',period_type='point_in_time')
    assert options([latest,initial])['comparisons']==['2018-11-30 to 2019-11-30']
    assert not options([initial,latest,point('2019-11-30',id='duplicate',period_type='point_in_time')])['comparisons']
    assert not options([point('FY2018'),point('FY2019',period_end='2019-03-31')])['comparisons']
    assert not options([point('H12019'),point('H22019')])['comparisons']
    assert not options([point('Q12019'),point('Q22020')])['comparisons']
    assert not options([point('FY2018'),point('6M2019')])['comparisons']
    assert not options([point('2019-02-29')])['single_periods']
    assert choices(options([]))==(CONTEXT,)


@pytest.mark.parametrize('base', [ExhibitCopy,ChartDecisionContext])
def test_per_finding_enumeration_is_in_provider_schema_and_enforced_during_parse(base):
    available = options([point('FY2018'),point('FY2019')],[point('7M2020')])
    schema=scoped_copy_schema(base,'f1',available,maximum=4 if base is ExhibitCopy else 8)
    values=schema.model_json_schema()['$defs']['BoundDriver_f1']['properties']['scope']['enum']
    assert set(values)==set(choices(available))
    for label in [*values,'7M2019 to 7M2020','FY2019 to 7M2020','as of December 31, 2019']:
        body=page(label) if base is ExhibitCopy else dict(decision='Check the contracts.',drivers=[driver(label)])
        if label in values:
            assert schema.model_validate(body).drivers[0].scope==label
        else:
            with pytest.raises(ValidationError):
                schema.model_validate(body)


@pytest.mark.parametrize('phrase', [
    'year-on-year', 'year over year','in 2019', 'in the previous period', 'a year ago',
    'in the same period', 'in Q12019', 'in the first half', '同比', '去年同期','在2019年',
])
def test_description_cannot_smuggle_in_an_unselected_endpoint(phrase):
    item=SourceDriver(**driver('7M2020',f'Attributes higher demand {phrase} to seasonality.'))
    with pytest.raises(ValueError,match='description'):
        check_driver_period(item, options([point('7M2020')]))


def test_no_date_expansion_and_no_period_borrowing_even_after_a_patch():
    selected=options([point('7M2020')])
    quotes=ExhibitPassages([dict(page=4,text='In the seven months ended July 31, 2020 orders varied.'),
                            dict(page=9,text='For the same period in 2019 another measure varied.')])
    bounded,=bind_source_drivers([SourceDriver(**driver('7M2020'))],quotes,options=selected)
    assert bounded.scope=='7M2020' and bounded.quote.page==4 and not bounded.continuation_quotes
    with pytest.raises(ValueError,match='Unsupported scope'):
        bind_source_drivers([SourceDriver(**driver('7M2019 to 7M2020'))],quotes,options=selected)
    assert unbound_comparison('Orders rose year-over-year.')
    assert not unbound_comparison('Check that the terms suit the collection cycle.')


def test_two_findings_cannot_swap_scopes_and_fail_fast_never_asks_for_repair():
    catalog={'a':dict(driver_periods=options([point('FY2018'),point('FY2019')])),
             'b':dict(driver_periods=options([point('7M2020')]))}
    bad=dict(a=page('FY2018 to FY2019'),b=page('FY2018 to FY2019'))
    good=dict(b=page('7M2020'),a=page('FY2018 to FY2019'))
    gw=strict_gateway(bad,good)
    with pytest.raises(LLMStructuredOutputError):
        write_selected_exhibits(gw, [], ['a','b'], {},catalog=catalog)
    assert len(gw.client.calls)==1
    assert tuple(gw.validation_failure['fields'][0]['loc'])==('b','drivers',0,'scope')
    result=write_selected_exhibits(strict_gateway(good), [], ['a','b'], {},catalog=catalog)
    assert [p.drivers[0].scope for p in result.pages]==['FY2018 to FY2019','7M2020']
