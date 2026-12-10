import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_interpretation import (
    ChartInterpretation, DRAFT_CODE, ExhibitCopy, InterpretedExhibits, exhibit_assurance, proof_aliases,
    repair_interpretations, saved_draft, write_selected_exhibits,
)
from adaptive_document_agent.models.executive_brief import BriefQuote


@pytest.mark.parametrize('failure', ['length', 'oversize', 'refusal', 'twice'])
def test_binding_retry_separates_truncation_from_completed_oversize_fields(failure):
    from pydantic import BaseModel
    from adaptive_document_agent.agent.chart_driver_binding_repair import DriverBindingAlternative, _binding_output
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    class Reply(BaseModel):
        edit_1: list[DriverBindingAlternative]
    calls = []
    original = [dict(role='user',content='Fixed original evidence')]
    def generate(messages,schema,**kwargs):
        assert kwargs['allow_repair'] is False
        calls.append((messages,kwargs['max_tokens']))
        if len(calls) == 1 or failure == 'twice':
            reason = dict(oversize='stop',refusal='content_filter').get(failure,'length')
            text = (json.dumps(dict(edit_1=[dict(scope='Original measure',description='a'*610)]))
                    if failure=='oversize' else 'incomplete-response')
            usage = SimpleNamespace(finish_reason=reason,model_dump=lambda **kwargs: {})
            response = SimpleNamespace(text=text,usage=usage,attempts=[])
            raise LLMStructuredOutputError('Rejected',response=response)
        return schema(edit_1=[dict(scope='Original measure',description='Reports a seasonal effect.')])
    args = SimpleNamespace(generate_structured=generate),original,Reply,1
    if failure in ('refusal','twice'):
        with pytest.raises(LLMStructuredOutputError):
            _binding_output(*args)
        assert len(calls) == (1 if failure=='refusal' else 2)
    else:
        assert _binding_output(*args).edit_1[0].description == 'Reports a seasonal effect.'
        assert len(calls) == 2 and calls[1][1] > calls[0][1] > 3200
        assert 'incomplete-response' not in str(calls[1])
        if failure == 'length':
            assert calls[0][0] == calls[1][0] == original
        else:
            assert 'string_too_long' in str(calls[1][0])


@pytest.mark.parametrize('failure', ['one_field', 'ambiguous', 'other_error'])
def test_direction_field_edit_fixes_only_an_unambiguous_message_owner(failure):
    from adaptive_document_agent.agent.retained_page_sources import AuthoredPageErrors
    from adaptive_document_agent.agent.chart_exhibit_copy_repair import repair_direction_fields
    title = 'Test funding for the planned expansion.'
    page = ChartInterpretation(finding='f1', judgment=title,
        qualification=title if failure=='ambiguous' else 'Timing remains uncertain.', passages=['p1.1'],
        drivers=[dict(scope='Capacity',description='Reports investment plans.',passages=['p1.2'])])
    original = InterpretedExhibits(pages=[page],omissions={})
    evidence = {key:BriefQuote(page=1,text=text) for key,text in [
        ('p1.1','Cash use varied across periods.'), ('p1.2','Management disclosed spending plans.')]}
    issues = {'iid':['Ambiguous historical claim']}
    if failure=='other_error':
        issues['other'] = ['Invalid passage']
    error = AuthoredPageErrors(issues,message_directions={'iid':['expansion']})
    replacement = 'Test whether available cash can fund the plan.'
    def reply(messages,schema,**kwargs):
        assert failure=='one_field' and kwargs['allow_repair'] is False
        assert list(schema.model_fields)==['edit_1']
        assert all(q.text in messages[-1]['content'] for q in evidence.values())
        return schema(edit_1=replacement)
    fixed = repair_direction_fields(SimpleNamespace(generate_structured=reply),original,error,
        {'f1':'iid'}, {'f1':{}},evidence,[])
    if failure=='one_field':
        assert fixed.pages[0].model_dump()=={**page.model_dump(),'judgment':replacement}
    else:
        assert fixed is None
    assert page.judgment==title


@pytest.mark.parametrize('mode', ['valid', 'still_long', 'truncation', 'unknown'])
def test_repeated_oversize_replaces_only_complete_fields_and_revalidates(mode):
    from pydantic import BaseModel, ConfigDict
    from adaptive_document_agent.agent.chart_driver_binding_repair import DriverBindingAlternative
    from adaptive_document_agent.agent.chart_exhibit_copy_repair import fit_driver_fields
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    class Choices(BaseModel):
        model_config = ConfigDict(extra='forbid')
        edit_1: list[DriverBindingAlternative]
    good = dict(scope='Sales',description='Reports seasonal demand.')
    long = 'Reports ' + 'seasonal demand ' * 40
    data = dict(edit_1=[good,dict(scope='Sales',description=long)])
    if mode=='unknown':
        data['unknown'] = True
    response = SimpleNamespace(text=json.dumps(data),usage=SimpleNamespace(
        finish_reason='length' if mode=='truncation' else 'stop'))
    error = LLMStructuredOutputError('Rejected',response=response)
    def respond(messages,schema,**kwargs):
        assert mode in ('valid','still_long') and list(schema.model_fields)==['shorten_1']
        assert 'excess_characters' in str(messages)
        return schema(shorten_1=[long, good['description'] if mode=='valid' else long])
    args = SimpleNamespace(generate_structured=respond), [], Choices, error
    if mode=='valid':
        assert fit_driver_fields(*args).model_dump()==dict(edit_1=[good,good])
    else:
        with pytest.raises(LLMStructuredOutputError):
            fit_driver_fields(*args)


def test_unbound_annual_scope_requires_model_choice_from_original_periods():
    from adaptive_document_agent.agent.chart_driver_binding_repair import _choose_bound_scopes
    packet = dict(edit_1=dict(periods=['FY2022', 'FY2023'], metric='Activity',
        previous=dict(scope='Year ended December 31, 2022'), selected_proof=[dict(page=1,text='In 2022, activity varied.')],
        validation=dict(date_hint=dict(unbound_calendar_dates=['2022-12-31']))))

    def choose(value):
        def reply(messages, schema, **kwargs):
            assert 'In 2022, activity varied.' in messages[-1]['content']
            return schema(edit_1=value)
        return _choose_bound_scopes(SimpleNamespace(generate_structured=reply), packet, [])

    assert choose('FY2022') == {'edit_1': 'FY2022'}
    assert choose(None) == {'edit_1': None}
    with pytest.raises(ValidationError):
        choose('2022-12-31')
    packet['edit_1']['previous']['scope'] = 'Activity'
    assert choose('FY2022') is None


def test_two_sided_row_scope_needs_exact_label_and_proof_without_a_predicate():
    from adaptive_document_agent.agent.reported_source_context import (
        QualifiedSourceCopy, qualified_source_statement, reported_source_components)
    name = 'Net increase/(decrease) in receivables'
    for scope, label, proof, accepted in [
            (name, name, name, True), (name, 'Receivables', name, False),
            (name, name, 'Receivables', False), ('Net increase', 'Net increase', 'Net increase', False),
            (name+' rose', name+' rose', name+' rose', False)]:
        q = BriefQuote(page=2,text=proof+' is shown in the table of annual movements.')
        item = QualifiedSourceCopy(scope=scope,description='reports annual movements in receivables.',quote=q)
        text = qualified_source_statement(item)
        _, parts = reported_source_components('Consider working capital. '+text, [q], labels=[label], declared=[item])
        assert bool(parts) is accepted


@pytest.mark.parametrize('gap', ['\n', '\nOther row\n'])
def test_wrapped_two_sided_measure_needs_contiguous_original_lines(gap):
    from adaptive_document_agent.agent.reported_source_context import (
        QualifiedSourceCopy, qualified_source_statement, reported_source_components)
    left = BriefQuote(page=2, text='Net increase/(decrease) in trade')
    right = BriefQuote(page=2, text='receivables     20   40')
    name = 'Net increase/(decrease) in trade receivables'
    page = SimpleNamespace(page_number=2, text=left.text+gap+right.text)
    item = QualifiedSourceCopy(scope=name,description='reports annual movements in receivables.',
                               quote=left, continuation_quotes=[right])
    text = qualified_source_statement(item)
    _, parts = reported_source_components('Consider working capital. '+text, [left,right],
        labels=[name], declared=[item], source_pages=[page])
    assert bool(parts) == (gap == '\n')


def test_source_date_feedback_distinguishes_fiscal_years_from_exact_cited_dates():
    from adaptive_document_agent.agent.source_context_periods import source_date_feedback
    text = 'Reports a change from June 30, 2024 to June 30, 2025.'
    periods = ['FY2024', 'FY2025', '2024-06-30']
    assert source_date_feedback('Reported trend', text, periods)['unbound_calendar_dates'] == ['2025-06-30']
    assert source_date_feedback('Reported trend', text, [*periods, '2025-06-30']) is None


def test_exhibit_overflow_preserves_all_standalone_and_driver_proof():
    refs = [f'p{i}.1' for i in range(1,11)]
    driver = dict(scope='Sales', description='Demand affected sales.', passages=refs[-2:])
    values = dict(judgment='Review demand.', qualification='Timing can vary.', passages=refs, drivers=[driver])
    exhibit = ExhibitCopy.model_validate(values)
    assert exhibit.passages == refs[:8]
    assert exhibit.drivers[0].passages == refs[-2:]
    assert values['passages'] == refs
    assert ExhibitCopy.model_validate({**values, 'passages': refs[-2:]}).passages == refs[-2:]
    all_nested = ExhibitCopy.model_validate({**values, 'drivers': [{**driver, 'passages': refs}]})
    assert all_nested.passages == refs[:1]
    assert all_nested.drivers[0].passages == refs
    from adaptive_document_agent.agent.chart_passages import ExhibitPassages
    dispersed = ExhibitCopy.model_validate({**values, 'drivers': [{**driver, 'passages': refs[-1:]}]})
    catalog = ExhibitPassages([dict(page=i, text=f'Original evidence item {i}.') for i in range(1,11)])
    with pytest.raises(ValueError, match='eight distinct'):
        catalog.citations(dispersed.passages)
    with pytest.raises(ValidationError, match='description'):
        ExhibitCopy.model_validate({**values, 'drivers': [{**driver, 'description': ''}]})


def test_chart_citations_join_only_selected_adjacent_source_offsets():
    from adaptive_document_agent.agent.chart_passages import ExhibitPassages
    chunks = ['Source segment.'] * 3 + [f'Item {i} from the original.' for i in range(3,12)]
    text = '\r\n  \r\n'.join(chunks)
    catalog = ExhibitPassages([dict(page=7, text=text), dict(page=8, text=text)])
    chosen = [f'p7.{i}' for i in [1,3,4,5,6,7,8,9,11]] + ['p8.1']
    proof = catalog.citations(chosen)
    assert [(q.page,q.text) for q in proof] == [
        (7,chunks[0]), (7,'\r\n  \r\n'.join(chunks[2:9])), (7,chunks[10]), (8,chunks[0])]
    assert catalog.citations(chosen[:8]) == [catalog[k] for k in chosen[:8]]
    with pytest.raises(ValueError, match='exact supplied'):
        catalog.citations([*chosen,'p8.99'])
    long_blocks = ['x'*950+str(i) for i in range(9)]
    catalog = ExhibitPassages([dict(page=1,text='\n\n'.join(long_blocks))])
    with pytest.raises(ValueError, match='eight distinct'):
        catalog.citations(list(catalog))


def test_unique_verbatim_citation_retains_original_span_without_borrowing_nearby_text():
    from adaptive_document_agent.agent.chart_passages import ExhibitPassages
    catalog = ExhibitPassages([
        dict(page=2, text='Terms apply. Loss was\n  (250). Demand is seasonal. Demand is seasonal.'),
        dict(page=9, text='Terms apply. The unit is USD.')])
    assert catalog.citations(['Loss was (250).']) == [BriefQuote(page=2, text='Loss was\n  (250).')]
    assert catalog.citations(['p9.1', 'Terms apply. The unit is USD.']) == [catalog['p9.1']]
    for bad in ('Terms apply.', 'Demand is seasonal.', 'Loss was 250.', 'loss was (250).',
                'oss was (250).', 'Loss was (250', 'Loss was (250). The unit is USD.', 'p9.99'):
        with pytest.raises(ValueError, match='exact supplied'):
            catalog.citations([bad])


@pytest.mark.parametrize('invalid_source', [False, True])
def test_overlong_driver_repair_changes_only_its_description(invalid_source):
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    driver = dict(scope='Prior year', description='Original complete source explanation. ' * 20,
                  passages=[] if invalid_source else ['p2.1'])
    page = dict(judgment='Review cash demand.', qualification='The timing varies.', passages=['p1.1'])
    raw = dict(f2={**page, 'drivers': [driver]}, f1=page)
    operations = []

    def generate(messages, schema, **kwargs):
        operations.append(schema.__name__)
        if schema.__name__ == 'SelectedExhibitCopy':
            usage = SimpleNamespace(finish_reason='stop', model_dump=lambda **kw: {})
            response = SimpleNamespace(text=json.dumps(raw), usage=usage, attempts=[])
            raise LLMStructuredOutputError('Schema validation failed', response=response)
        assert list(schema.model_fields) == ['edit_1']
        assert messages[0]['content'] == 'Complete original source packet'
        assert 'p2.1' in messages[-1]['content']
        return schema(edit_1='Reported seasonal cash needs.')

    args = (SimpleNamespace(generate_structured=generate), [dict(role='user', content='Complete original source packet')],
            ['f1', 'f2'], {'f3': 'Covered elsewhere.'})
    if invalid_source:
        with pytest.raises(LLMStructuredOutputError):
            write_selected_exhibits(*args)
        assert operations == ['SelectedExhibitCopy']
    else:
        authored = write_selected_exhibits(*args)
        assert operations == ['SelectedExhibitCopy', 'ExhibitDriverDescriptions']
        assert [p.finding for p in authored.pages] == ['f1', 'f2']
        assert authored.pages[0].model_dump(exclude={'finding', 'drivers'}) == page
        assert authored.pages[1].drivers[0].model_dump() == {**driver, 'description': 'Reported seasonal cash needs.'}


@pytest.mark.parametrize('overlong_reply', [False, True])
def test_scope_and_description_repairs_bind_each_original_field(overlong_reply):
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    scope = 'Annual comparison and interim period ' * 6
    description = 'The source refers to the annual comparison and interim period.'
    page = dict(judgment='Review collections.', qualification='Timing is uncertain.', passages=['p1.1'],
        drivers=[dict(scope=scope, description=description, passages=['p1.2']),
                 dict(scope='Receivables', description='Reports changes in ' + 'collections ' * 53, passages=['p1.3'])])
    def generate(messages, schema, **kwargs):
        if schema.__name__ == 'SelectedExhibitCopy':
            usage = SimpleNamespace(finish_reason='stop', model_dump=lambda **kw: {})
            response = SimpleNamespace(text=json.dumps(dict(f1=page)), usage=usage, attempts=[])
            raise LLMStructuredOutputError('Schema validation failed', response=response)
        assert 'maximum_characters' in messages[-1]['content']
        return schema(edit_1=scope if overlong_reply else 'Collections', edit_2=description)
    args = SimpleNamespace(generate_structured=generate), [], ['f1'], {}
    if overlong_reply:
        with pytest.raises(ValidationError):
            write_selected_exhibits(*args)
    else:
        revised = write_selected_exhibits(*args).pages[0]
        assert [x.model_dump() for x in revised.drivers] == [
            {**page['drivers'][0], 'scope':'Collections'}, {**page['drivers'][1], 'description':description}]


def test_compound_rate_names_its_verified_metric_and_both_periods():
    from adaptive_document_agent.agent.chart_series_context import selected_rate
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog
    from tests.test_scoped_presentation_recovery import _linked_result
    case = _linked_result()
    insight = case.insights[0].model_copy(update={'kind':'calculated_result'})
    case.analysis_plan[0].analysis_type = 'cagr'
    calc = next(v for v in calculation_catalog(case.observations).values() if v['kind'] == 'cagr')
    case.analysis_results[0].result = calc['value']
    matched = selected_rate(case, insight, set(case.analysis_results[0].input_observation_ids))
    assert matched == (calc['id'], f"Calculated CAGR for Revenue was {calc['display']} from FY2023 to FY2025.")


def test_selected_calculation_requires_the_original_task_complete_input_series_and_recomputed_value():
    from adaptive_document_agent.agent.chart_series_context import selected_rate
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog
    from tests.test_scoped_presentation_recovery import _linked_result
    case = _linked_result()
    insight = case.insights[0].model_copy(update={'kind':'calculated_result'})
    primary = set(case.analysis_results[0].input_observation_ids)
    catalog = calculation_catalog(case.observations)
    calc = next(c for c in catalog.values() if c['kind']=='percentage_change')
    case.analysis_results[0].result = calc['value']
    assert selected_rate(case, insight, primary) == (calc['id'],
        f"The calculated increase in Revenue was {calc['display']} from {calc['periods'][0]} to {calc['periods'][-1]}.")
    assert selected_rate(case, insight, set()) is None
    assert selected_rate(case, insight.model_copy(update={'kind':'reported_fact'}), primary) is None
    case.analysis_results[0].result += .01
    assert selected_rate(case, insight, primary) is None


def test_parallel_exhibit_groups_keep_fixed_order_and_reject_incomplete_siblings():
    from threading import Barrier
    refs = ['f1', 'f2', 'f3', 'f4', 'f5']
    page = dict(judgment='Monitor demand.',qualification='Timing varies.',passages=['p1'])
    for reject in (False,True):
        barrier = Barrier(2,timeout=8)
        def answer(messages,schema,**kwargs):
            fields = list(schema.model_fields)
            assert ', '.join(fields) in messages[-1]['content']
            barrier.wait()
            if reject and 'f4' in fields:
                raise ValueError('Source unavailable')
            return schema(**{key:page for key in fields})
        gateway = SimpleNamespace(generate_structured=answer,discovery_workers=2)
        if reject:
            with pytest.raises(ValueError,match='Source unavailable'):
                write_selected_exhibits(gateway,[],refs,{'f6':'Redundant.'})
        else:
            complete = write_selected_exhibits(gateway,[],refs,{'f6':'Redundant.'})
            assert [p.finding for p in complete.pages] == refs and complete.omissions == {'f6':'Redundant.'}


def test_long_chart_driver_keeps_qualifications_and_original_citations():
    first = 'Reports ' + 'source-supported details ' * 16 + 'for the period.'
    second = 'Explains ' + 'the conditions for recognition ' * 7 + 'in the period. They apply throughout.'
    driver = dict(scope='Period', passages=['p3.5', 'p3.7'], description=first + ' ' + second)
    page = dict(judgment='Monitor liquidity.', qualification='Seasonality limits interpretation.',
                passages=['p3.5'], drivers=[driver])
    parts = ExhibitCopy.model_validate(page).drivers
    assert [part.model_dump() for part in parts] == [{**driver, 'description': s} for s in (first, second)]
    with pytest.raises(ValidationError):
        ExhibitCopy.model_validate({**page, 'drivers': [driver] * 4})


@pytest.mark.parametrize('fault', ['none', 'unrelated', 'overlap', 'invalid_repair'])
def test_mixed_exhibit_errors_preserve_evidence_and_apply_only_complementary_edits(fault):
    from adaptive_document_agent.agent.chart_decision_context import bind_source_drivers
    from adaptive_document_agent.agent.chart_exhibit_copy_repair import repair_mixed_fields
    from adaptive_document_agent.agent.retained_page_sources import AuthoredPageErrors
    from adaptive_document_agent.models import DocumentPage

    quote = BriefQuote(page=1, text='The supplier extended credit. Bills mature after 90 days.')
    source = {'p1.1': quote}
    bad = 'Reports that bills mature after 90 days.'
    good = 'Reports that the supplier offered extended credit.'
    pages = [ChartInterpretation(finding='f1', judgment='Monitor supplier terms.',
        qualification='Renewal is uncertain.', passages=['p1.1'],
        drivers=[dict(scope='Supplier terms', description=bad, passages=['p1.1'])]),
        ChartInterpretation(finding='f2', judgment='Require sustained improvement in profitability.',
        qualification='Costs remain uncertain.', passages=['p1.1'])]
    draft = InterpretedExhibits(pages=pages, omissions={'f3': 'Other topic.'})
    before = draft.model_dump()
    bound = bind_source_drivers(pages[0].drivers, source, pages={1:quote.text})
    page = SimpleNamespace(title='Supplier terms', source_context=bound, companion_ids=[])
    selection = SimpleNamespace(decisions=[SimpleNamespace(insight_id='one', page=page)])
    result = SimpleNamespace(observations=[], document=SimpleNamespace(pages=[DocumentPage(page_number=1, text=quote.text)]))
    context = dict(findings=[dict(insight=dict(id='one'), observation_ids=[])],
                   source_pages=[dict(page=1, text=quote.text)])
    issues = {'one': ['Unbound term'], 'two': ['Direction lacks periods']}
    if fault == 'unrelated':
        issues['third'] = ['Unrelated defect']
    error = AuthoredPageErrors(issues, source_context_errors={'one':[dict(index=0)]},
        message_directions={'one' if fault == 'overlap' else 'two':['improvement']})
    calls = []
    def reply(messages, schema, **kwargs):
        calls.append(schema.__name__)
        if schema.__name__ == 'ChartDriverBindingAlternatives':
            return schema(edit_1=[dict(scope='Supplier terms', description=bad if fault == 'invalid_repair' else good)])
        assert schema.__name__ == 'ExhibitDecisionFields'
        return schema(edit_1='Test whether earnings can sustain operations.')
    repaired = repair_mixed_fields(SimpleNamespace(generate_structured=reply), draft, selection, error,
        {'f1':'one','f2':'two'}, {'f2':{}}, context, source, result, [])
    assert before == draft.model_dump()
    if fault != 'none':
        assert repaired is None
        assert len(calls) == int(fault == 'invalid_repair')
        return
    assert calls == ['ChartDriverBindingAlternatives', 'ExhibitDecisionFields']
    before['pages'][0]['drivers'][0]['description'] = good
    before['pages'][1]['judgment'] = 'Test whether earnings can sustain operations.'
    assert repaired.model_dump() == before


@pytest.mark.parametrize('valid',[True,False])
def test_driver_binding_alternatives_keep_original_proof_and_reject_an_invented_flow_window(valid):
    from adaptive_document_agent.agent.chart_driver_binding_repair import repair_driver_bindings
    from adaptive_document_agent.agent.chart_decision_context import bind_source_drivers
    from adaptive_document_agent.models import DocumentPage
    quote = BriefQuote(page=1,text='As of June 30, 2024 management attributed inventory to overseas expansion.')
    source = {'p1.1':quote}
    bad = 'Reports that overseas expansion affected inventory for the six months ended June 30, 2024.'
    good = 'Reports that overseas expansion affected the inventory balance as of June 30, 2024.'
    draft = InterpretedExhibits(pages=[ChartInterpretation(finding='f1',judgment='Monitor stock.',
        qualification='Demand is uncertain.',passages=['p1.1'],
        drivers=[dict(scope='Inventory',description=bad,passages=['p1.1'])])],omissions={})
    bound = bind_source_drivers(draft.pages[0].drivers,source,pages={1:quote.text})
    page = SimpleNamespace(title='Inventory',source_context=bound,companion_ids=[])
    selection = SimpleNamespace(decisions=[SimpleNamespace(insight_id='iid',page=page)])
    result = SimpleNamespace(observations=[],document=SimpleNamespace(pages=[DocumentPage(page_number=1,text=quote.text)]))
    context = dict(findings=[dict(insight=dict(id='iid'),observation_ids=[])],
                   source_pages=[dict(page=1,text=quote.text)])
    def reply(messages,schema,**kwargs):
        return schema(edit_1=[dict(scope='Inventory',description=text) for text in (bad,good if valid else bad)])
    repaired=repair_driver_bindings(SimpleNamespace(generate_structured=reply),draft,selection,
        {'iid':[dict(index=0)]},{'f1':'iid'},context,source,result,[])
    assert draft.pages[0].drivers[0].description==bad
    if valid:
        assert repaired.pages[0].drivers[0].description==good
        assert repaired.pages[0].drivers[0].passages==['p1.1']
    else:
        assert repaired is None


def test_native_duration_exhibit_keeps_authorized_interim_cell_and_annual_calculation_separate():
    from adaptive_document_agent.agent.reported_period_exhibit import reported_period_exhibit
    from adaptive_document_agent.models import ChartPlan
    from tests.test_scoped_presentation_recovery import _linked_result

    case = _linked_result()
    template = case.observations[0]
    case.observations = [template.model_copy(update=dict(
        id=period, period=period, value=value, raw_value=str(value), unit='days', unit_scale=1,
        currency=None, metric_original='Collection period', table_id='table', row_id=0))
        for period, value in [('FY2023', 61), ('FY2024', 52), ('4M2025', 78)]]
    rows = [dict(id=o.id) for o in case.observations]
    annual = ChartPlan(id='annual', chart_type='line', title='Collection period',
                       question='What was reported?', observation_ids=['FY2023', 'FY2024'])
    result = reported_period_exhibit(case, annual, ['4M2025'], rows)
    assert result.id != annual.id and result.chart_type == 'bar'
    assert result.observation_ids == ['FY2023', 'FY2024', '4M2025']
    assert annual.observation_ids == ['FY2023', 'FY2024']
    assert reported_period_exhibit(case, result, ['4M2025'], rows) == result
    assert reported_period_exhibit(case, annual, [], rows) == annual
    case.observations[-1].row_id = 1
    assert reported_period_exhibit(case, annual, ['4M2025'], rows) == annual
    case.observations[-1].row_id = 0
    for o in case.observations:
        o.unit, o.currency = 'currency', 'RMB'
    assert reported_period_exhibit(case, annual, ['4M2025'], rows) == annual


@pytest.mark.parametrize('invalid_format', [False, True])
def test_correction_preserves_other_exhibits_and_the_complete_literal_proof(invalid_format):
    def page(ref, proof):
        return ChartInterpretation(finding=ref, judgment='Cash conversion matters for funding.',
                                   qualification='Seasonality limits the comparison.', passages=[proof])

    second = page('f2', 'b').model_dump()
    second['drivers'] = [dict(scope='Collections', description='The source attributes the change to timing.',
                              passages=['remote'])]
    original = InterpretedExhibits(pages=[page('f1', 'a'), second], omissions={'f3': 'Redundant.'})
    proofs = {key: BriefQuote(page=n, text=text) for key, n, text in
              [('a', 1, 'Original first disclosure.'), ('b', 10, 'Original second disclosure.'),
               ('c', 12, 'Supporting nearby disclosure.'), ('remote', 250, 'Original driver disclosure.')]}
    catalog = {'f1': {'source_pages': [1]}, 'f2': {'source_pages': [11]}}
    corrected = page('f2', 'c').model_copy(update={'judgment': 'Funding depends on collections.'})
    def author(messages, schema, **kwargs):
        packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
        assert set(packet['owners']) == {'f2'}
        assert packet['original_passages'] == {key: proofs[key].text for key in ('b', 'c', 'remote')}
        if invalid_format:
            if schema.__name__ == 'ExhibitPageCorrections':
                from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
                raise LLMStructuredOutputError('Schema validation failed', response=SimpleNamespace(
                    text='{"pages":[]}', usage=SimpleNamespace(finish_reason='stop')))
            assert list(schema.model_fields) == ['f2']
            return schema(f2=corrected.model_dump(exclude={'finding'}))
        return schema(pages=[corrected])

    args = (original, {'f2': 'Explain working capital.'}, catalog, proofs, [], 'Use the verified exhibit.')
    result = repair_interpretations(SimpleNamespace(generate_structured=author), *args)
    assert result.pages == [original.pages[0], corrected]
    assert result.omissions == original.omissions
    wrong = SimpleNamespace(generate_structured=lambda messages, schema, **kwargs: schema(pages=[page('f1', 'a')]))
    with pytest.raises(ValueError, match='complete requested finding'):
        repair_interpretations(wrong, *args)


def test_short_source_ids_and_unapproved_checkpoint_require_identical_input():
    source = [BriefQuote(page=n, text='Physical source paragraph ' + str(i)) for i, n in enumerate([11, 7, 11])]
    assert proof_aliases(dict(enumerate(source))) == dict(zip(['p11.1', 'p7.1', 'p11.2'], source))
    page = ChartInterpretation(finding='f1', judgment='Consider the funding needs.',
                               qualification='The timing is uncertain.', passages=['p11.2'])
    draft = InterpretedExhibits(pages=[page], omissions={})
    data = dict(signature='matching', draft=draft.model_dump(), final_presentation_approval=False)
    warning = SimpleNamespace(code=DRAFT_CODE, message=json.dumps(data))
    result = SimpleNamespace(validation_warnings=[warning])
    assert saved_draft(result, 'matching') == draft
    assert saved_draft(result, 'changed') is None
    warning.message = json.dumps(dict(data, final_presentation_approval=True))
    assert saved_draft(result, 'matching') is None


def test_split_duration_geometry_and_stale_annual_labels():
    from adaptive_document_agent.extraction.borderless_layout import SourceLine
    from adaptive_document_agent.extraction.period_header_geometry import conflicting_period_header, geometric_periods
    def tier(text, left, right):
        return SourceLine(text, [(0, len(text), left, right)])
    sources = [tier('For the nine', 180, 220), tier('months ended', 177, 223),
               SourceLine('For the year ended December 31, September 30,',
                          [(0, 31, 50, 150), (32, 45, 177, 223)])]
    years = SourceLine('2021 2022 2023 2024', [(5*i,5*i+4,40+i*50,60+i*50) for i in range(4)])
    result = geometric_periods(sources, years, 4)
    assert result == ['FY2021', 'FY2022', 'FY2023', '9M2024']
    lines = [s.text for s in [*sources, years]]
    assert not conflicting_period_header(lines, result)
    assert conflicting_period_header(lines, [*result[:-1], 'FY2024'])
    assert conflicting_period_header(['For the year ended/As of December 31,', years.text], result)
    assert not conflicting_period_header(['Sales rose in the first nine months.', years.text], result)


def test_exhibit_assurance_only_labels_periods_with_unanimous_explicit_marks():
    rows = [dict(period=p, assurance=s) for p, s in [('FY2022','audited'), ('FY2022','unknown'),
                   ('2024-09-30','unknown'), ('2024-12-31','unaudited'), ('2024-12-31','unaudited')]]
    assert exhibit_assurance(rows) == 'The figures for 2024-12-31 are unaudited.'


@pytest.mark.parametrize(('clause','term','expected'), [
    ('Meet obligations as they fall due', 'fall', True),
    ('Margins fell due to pricing', 'fell', False),
    ('Reassess if subsequent disclosures show those risks easing or worsening', 'easing', True),
    ('Reassess if subsequent disclosures show those risks easing or worsening', 'worsening', True),
    ('The stance would strengthen if audited results show sustained earnings without material margin deterioration',
     'deterioration', True),
    ('The margin deterioration was material', 'deterioration', False),
    ('Test the unit cost while distinguishing total spending for network growth from price pressure', 'growth', True),
    ('Distinguish reported network growth from price pressure', 'growth', False),
])
def test_conditional_direction_is_distinct_from_historical_fact(clause,term,expected):
    from adaptive_document_agent.validation.direction_scope import nonhistorical_direction
    i=clause.index(term)
    assert nonhistorical_direction(clause,i,i+len(term)) is expected


def test_same_named_rows_in_different_table_sections_keep_their_own_label():
    from adaptive_document_agent.services.presentation_labels import table_row_heading
    from tests.test_scoped_presentation_recovery import _linked_result
    row = _linked_result().observations[0]
    def section(name, row_id):
        return row.model_copy(update={'table_id': 't', 'row_id': row_id,
            'metric_original': 'Borrowings', 'dimensions': {'section': name}})
    current, later = section('Current', 1), section('Non-current', 4)
    assert table_row_heading('Borrowings', [current], [current, later]) == 'Borrowings (Current)'
    assert table_row_heading('Borrowings', [later], [current, later]) == 'Borrowings (Non-current)'
    assert table_row_heading('Borrowings', [later], [later]) == 'Borrowings'
def test_first_rejected_chart_draft_can_resume_only_against_its_exact_unapproved_packet():
    import json
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_interpretation import DRAFT_CODE, retry_draft_issue, saved_draft
    from adaptive_document_agent.models import ValidationIssue

    signature='a'*64
    draft=dict(pages=[dict(finding='f1',judgment='Check available capacity.',qualification='Timing matters for capacity.',
                           passages=['p1.1'])],omissions={})
    def issue(**updates):
        payload=dict(signature=signature,draft=draft,error='insight_x: unsupported wording',final_presentation_approval=False)
        return ValidationIssue(code='chart_interpretation_draft_rejected',severity='warning',stage='presentation',
                               message=json.dumps({**payload,**updates}))
    def resume(*items):
        return retry_draft_issue(SimpleNamespace(validation_warnings=items))
    checkpoint=resume(issue())
    assert checkpoint.code==DRAFT_CODE and json.loads(checkpoint.message)['final_presentation_approval'] is False
    source=SimpleNamespace(validation_warnings=[checkpoint])
    assert saved_draft(source,signature).pages[0].finding=='f1'
    assert saved_draft(source,'b'*64) is None
    assert resume(issue(signature=None)) is None and resume(issue(signature='')) is None
    assert resume(issue(final_presentation_approval=True)) is None and resume(issue(draft={})) is None
    assert resume(issue(error='Unknown exhibit ID')) is None
    legacy=issue()
    payload=json.loads(legacy.message)
    del payload['signature']
    legacy=legacy.model_copy(update=dict(message=json.dumps(payload)))
    assert resume(legacy) is None and resume(checkpoint,legacy).message==checkpoint.message


@pytest.mark.parametrize('assign', [True, False])
def test_incomplete_selected_group_keeps_intact_copy_and_requires_model_to_assign_loose_drivers(assign):
    from adaptive_document_agent.agent.chart_interpretation import write_selected_exhibits
    from adaptive_document_agent.models.executive_brief import BriefQuote
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    page = dict(judgment='Assess recurring demand.', qualification='The source highlights seasonality.', passages=['p2.1'])
    driver = dict(scope='Seasonal demand', description='Reports increased orders during the season.', passages=['p8.1'])
    sources = {f'p{n}.1':BriefQuote(page=n,text=f'This is the original passage for disclosed period {n}.')
               for n in [2,3,8,22]}
    catalog = {'f2':dict(source_pages=[2]), 'f7':dict(source_pages=[3]), 'f9':dict(source_pages=[22])}
    calls = []
    def generate(messages, schema, **kwargs):
        calls.append(schema.__name__)
        if len(calls) == 1:
            usage = SimpleNamespace(finish_reason='stop', model_dump=lambda **kw: {})
            raise LLMStructuredOutputError('Invalid completed response', response=SimpleNamespace(
                usage=usage, attempts=[], text=json.dumps({'f2':page, 'drivers':[driver]})))
        data = json.loads(messages[-1]['content'].split('\n',1)[1].rsplit('\n',1)[0])
        assert data['missing_findings'] == ['f7'] and set(data['selected_findings']) == {'f2','f7'}
        assert set(data['original_passages']) == {'p2.1','p3.1','p8.1'}
        assert data['unassigned_drivers']['driver_1'] == driver
        assert 'f2' not in schema.model_fields
        return schema(f7={**page,'passages':['p3.1']}, driver_1=dict(
            finding='f2' if assign else None, reason='Checked the measure and its cited passage.'))
    answer = write_selected_exhibits(SimpleNamespace(generate_structured=generate),
        [dict(role='system',content='Use only the original passages.')], ['f2','f7'], {'f9':'Unselected.'},
        catalog=catalog, source=sources)
    assert calls == ['SelectedExhibitCopy','MissingExhibitCopy']
    assert [p.finding for p in answer.pages] == ['f2','f7'] and answer.omissions == {'f9':'Unselected.'}
    assert answer.pages[0].model_dump(exclude={'finding','drivers'}) == page
    assert [d.model_dump() for d in answer.pages[0].drivers] == ([driver] if assign else [])
    assert answer.pages[1].passages == ['p3.1']
