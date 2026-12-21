"""Evidence ownership, literal offsets, bounded ranking and strict first failure."""
import ast
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.chart_exhibit_evidence import DisplayEvidence, writing_packet
from adaptive_document_agent.agent.chart_interpretation import (
    ChartInterpretation, InterpretedExhibits, write_selected_exhibits,
)
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_diagnostics import record_rejection
from adaptive_document_agent.agent.retained_page_sources import AuthoredPageErrors
from adaptive_document_agent.agent.value_scorer import AnalysisValueScorer, _ranking_packet
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings, MockLLMClient, ProviderName
from adaptive_document_agent.services.llm.exceptions import LLMResponseError, LLMStructuredOutputError
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from tests.test_candidate_scoring_batches import score_fixture
from tests.test_mixed_period_claim_validation import _sample_revenue_mixed_observations


def strict_gateway(*replies):
    return LLMGateway(MockLLMClient(list(replies)), LLMSettings(
        provider=ProviderName.MOCK, stop_on_first_error=True), cache_enabled=False)


def test_annual_and_interim_proof_is_shared_and_failure_is_located_before_recovery():
    evidence = _sample_revenue_mixed_observations()
    source = ExhibitPassages([dict(page=1, text='  Revenue by period.'),
                              dict(page=31, text='Renewal terms are subject to negotiation.')])
    fixed = DisplayEvidence(tuple(o.id for o in evidence[2:]), '', '')
    page = ChartInterpretation(finding='item', judgment='Test whether customers renew.',
        qualification='Reported growth does not establish customer loyalty.', passages=['p1.1','p31.1'])
    catalog = {'item': dict(rows=[o.period for o in evidence[:2]],
                            companion_rows=[o.period for o in evidence[2:]]), 'other': {}}
    packet = writing_packet(dict(findings=catalog, profile={},
        original_passages={k:q.text for k,q in source.items()}), ['item'], {'item':'Keep'}, {'item':[1]}, '')
    assert list(packet['findings']) == ['item']
    assert packet['findings']['item']['companion_rows'] == ['6M2020','6M2021']
    assert packet['original_passages']['p31.1'] == source['p31.1'].text
    slide = PresentationSlide(id='i', slide_type='analysis', title='Revenue',
        message=fixed.bind(page,[]).message(page.judgment+' '+page.qualification),
        observation_ids=[o.id for o in evidence])
    issues = ClaimValidator().validate_slide(slide,evidence)
    assert issues and issues[0].offending_direction == 'growth'
    error = AuthoredPageErrors({'i':[issues[0].message]}, claim_details={'i':[issues[0].model_dump()]})
    result = SimpleNamespace(validation_warnings=[])
    gw = strict_gateway('do not send')
    with pytest.raises(LLMResponseError,match='before recovery'):
        record_rejection(gw, result, InterpretedExhibits(pages=[page],omissions={}),
            {'item':{'insight':{'id':'i'}}}, catalog, source, {'item':error.by_insight['i']}, error=error)
    failure = gw.validation_failure['failures'][0]
    assert failure['claims'][0]['locations'] == [dict(field='qualification',start=9,end=15)]
    assert failure['proof']['p1.1']['start'] == 2
    assert failure['proof']['p31.1']['page'] == 31
    assert result.validation_warnings[-1].severity == 'error'
    with pytest.raises(LLMResponseError,match='previous validation'):
        gw.generate_text([],stage='presentation')
    assert not gw.client.calls
    slide.message = 'Test renewal terms. Customer loyalty remains uncertain.'
    assert not ClaimValidator().validate_slide(slide,evidence)


def test_invalid_copy_schema_stops_at_first_request_and_does_not_log_inputs():
    gw = strict_gateway({'item':{'judgment':'SENSITIVE'}}, 'no second call')
    with pytest.raises(LLMStructuredOutputError):
        write_selected_exhibits(gw, [], ['item'], {}, catalog={'item':{}}, source={})
    assert gw.validation_failure['fields']
    assert 'SENSITIVE' not in str(gw.validation_failure)
    assert len(gw.client.calls) == 1


def test_ranking_uses_capacity_and_keeps_global_comparison_and_exact_order():
    candidates,index,profile,client,gateway = score_fixture(count=81)
    gateway.settings = LLMSettings(provider=ProviderName.OPENAI, model='test',discovery_workers=1)
    client.request_policy = lambda **kwargs: {'output_token_limit':12000}
    profile.important_tables = ['Inventory item'*1400]
    profile.data_quality_notes = ['Unknown basis on one page.']
    before = profile.model_dump()
    AnalysisValueScorer(gateway).score(candidates,index,profile)
    assert list(map(len,client.targets)) == [40,40,1]
    for messages in client.calls:
        data = ast.literal_eval(messages[-2]['content'].split('\n',1)[1].rsplit('\n',1)[0])
        assert len(data['candidates']) == 81
        assert 'important_tables' not in data['document_profile']
        assert data['document_profile']['data_quality_notes'] == profile.data_quality_notes
    assert profile.model_dump() == before


def test_reference_order_and_missing_observations_never_shift_evidence():
    packet = dict(document_profile={},observation_id_catalog=['b','a'])
    observations = {'a':['FY2018','(12)','kg',None,'A',{},['sample'],[3]],
                    'b':['FY2019','0','kg',None,'B',{},['sample'],[8]]}
    data = _ranking_packet(packet, observations)
    assert data['observations_by_ref'] == [observations['b'], observations['a']]
    assert _ranking_packet(packet,{'a':observations['a']})['observations_by_id'] == {'a':observations['a']}


def test_strict_truncated_ranking_does_not_split_or_retry():
    candidates,index,profile,client,gateway = score_fixture(count=22,always_truncated=True)
    gateway.settings.stop_on_first_error=True
    with pytest.raises(LLMStructuredOutputError):
        AnalysisValueScorer(gateway).score(candidates,index,profile)
    assert len(client.calls) == 1


@pytest.mark.parametrize('invalid_selection', [True, False])
def test_writer_sees_both_series_and_first_rejection_stops_without_paid_correction(invalid_selection):
    from adaptive_document_agent.agent.chart_interpretation import chart_interpretation_selection
    from adaptive_document_agent.models import DocumentProfile

    observations = _sample_revenue_mixed_observations()
    for o in observations:
        o.table_id, o.row_id = 'table', 1
    refs = ['f1','f2'] if invalid_selection else ['f1']
    result = SimpleNamespace(document=SimpleNamespace(sha256='d',pages=[]),
        observations=observations, profile=DocumentProfile(), validation_warnings=[],
        analysis_plan=[], insights=[SimpleNamespace(id=r, kind='evidence') for r in refs])
    context = dict(profile={}, selection_capacity=2,
        source_rows=[dict(id=o.id, amount_literal=o.raw_value) for o in observations],
        source_pages=[dict(page=1,text='Revenue by period in the original source.')],
        findings=[dict(insight=dict(id=r,narrative='Revenue',implication=None,watch_item=None,driver=None),
                       selectable=True, observation_ids=[o.id for o in observations[:2]]) for r in refs])
    charts = {r:SimpleNamespace(id='same') for r in refs}
    ranking = dict(ordered_insight_ids=refs, reasons={r:'Read this measure.' for r in refs})
    invalid = dict(f1=dict(
        judgment=dict(subject='customer loyalty', role='risk_test', passages=['p1.1']),
        qualification=dict(subject='Renewals', role='uncertainty', passages=['p1.1'], contrast=None),
        drivers=[dict(scope='FY2020', movement=None, subject='demand',
                      relation='reported_context', passages=['p900.2'])]))
    gw = strict_gateway(ranking,invalid,'unused')
    with pytest.raises(LLMResponseError):
        chart_interpretation_selection(gw,result,context,charts)
    if invalid_selection:
        assert len(gw.client.calls)==1
        assert gw.validation_failure['validation']=='exhibit_selection'
    else:
        assert len(gw.client.calls)==2
        payload=json.loads(gw.client.calls[-1][-1]['content'].split('\n',1)[1].rsplit('\n',1)[0])
        item=payload['findings']['f1']
        assert [row['period'] for row in item['companion_rows']]==['6M2020','6M2021']
        assert [row['period'] for row in item['rows']]==['FY2019','FY2020']
        failure=gw.validation_failure['failures'][0]
        assert gw.validation_failure['validation']=='exhibit_facts'
        assert failure['proof']['p900.2'] is None
        assert 'drivers[0]' in failure['problems']
