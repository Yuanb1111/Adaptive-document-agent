from adaptive_document_agent.agent.chart_decision_context import literal_interim_scope
from adaptive_document_agent.models.executive_brief import BriefQuote


def test_separately_sourced_qualifications_fit_within_the_retained_page_contract():
    import pytest
    from adaptive_document_agent.agent.chart_decision_context import ChartDecisionContext
    rows = [dict(scope=f'Source topic {i}',description='describes the supported qualification.',
                 passages=[f'p{i}.1']) for i in range(1,10)]
    assert len(ChartDecisionContext(decision='Assess the source.', drivers=rows[:8]).drivers) == 8
    with pytest.raises(ValueError):
        ChartDecisionContext(decision='Assess the source.', drivers=rows)


def test_full_passage_requires_model_choice_and_exact_source_continuity():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_decision_context import (
        ChartDecisionContext, bind_chart_drivers, complete_driver_passages)
    source = {f'p1.{i}': BriefQuote(page=1, text=f'Original table row {i}.') for i in range(1, 10)}
    original = '\n'.join(q.text for q in source.values())
    refs = list(source)[::2]
    draft = ChartDecisionContext(decision='Check the reconciliation.', drivers=[
        dict(scope='Cash flow', description='describes the original reconciliation.', passages=refs)])
    calls = []

    def reply(messages, schema, **kwargs):
        calls.append(messages)
        return schema(use_continuous_passages=len(calls) == 2, reason='Independent simulated decision.')

    gw = SimpleNamespace(generate_structured=reply)
    assert not complete_driver_passages(gw, draft, source, {1: original})
    revised, _ = complete_driver_passages(gw, draft, source, {1: original})
    bound, = bind_chart_drivers(revised, source, pages={1:original})
    assert bound.quote.text == original
    assert draft.drivers[0].passages == refs and revised.drivers[0].passages == list(source)
    assert not complete_driver_passages(gw, draft, source, {1:original.replace('\n', ' extra ')})
    assert len(calls) == 2


def test_driver_preserves_four_passages_and_rejects_unknown_or_excess_proof():
    import pytest
    from pydantic import ValidationError
    from adaptive_document_agent.agent.chart_decision_context import ChartDecisionContext, bind_chart_drivers

    source = {f'p{i}.1': BriefQuote(page=i, text=f'The original disclosure on page {i}.')
              for i in range(1, 5)}
    driver = dict(scope='Operating performance', description='describes results across periods',
                  passages=list(source))
    decision = 'Weigh operating performance against the funding outlook.'
    context = ChartDecisionContext(decision=decision, drivers=[driver])
    bound, = bind_chart_drivers(context, source)
    assert bound.proof_quotes == list(source.values())
    with pytest.raises(ValueError, match='exact original passage IDs'):
        bind_chart_drivers(context, dict(list(source.items())[:-1]))
    source['p1.2'] = BriefQuote(page=1, text='The second passage on this page.')
    refs = ['p1.1', 'p1.2', 'p2.1', 'p3.1', 'p4.1']
    more = ChartDecisionContext(decision=decision, drivers=[{**driver, 'passages': refs}])
    literal = source['p1.1'].text + '\n\n  ' + source['p1.2'].text
    packed, = bind_chart_drivers(more, source, pages={1: literal})
    assert packed.quote.text == literal
    assert packed.continuation_quotes == [source[k] for k in refs[2:]]
    with pytest.raises(ValueError, match='four distinct'):
        bind_chart_drivers(more, source, pages={1: literal.replace('\n\n', ' omitted words ')})
    with pytest.raises(ValidationError):
        ChartDecisionContext(decision=decision, drivers=[{**driver, 'passages': ['ref'] * 17}])


def test_expanded_interim_discussion_requires_literally_dated_proof():
    quote = BriefQuote(page=3, text='Sales in the six months ended June 30, 2022 reached ten units, '
                       'compared with twelve during the same period in 2023.')
    assert literal_interim_scope('Revenue (6M2022–6M2023)', [quote]) == (
        'Revenue (the six months ended June 30, 2022 and the same period in 2023)')
    for scope in ('9M2022–9M2023', '6M2023', 'FY2022'):
        assert literal_interim_scope(scope, [quote]) == scope
    other = BriefQuote(page=4, text='Other revenue in the six months ended July 31, 2022 also varied.')
    assert literal_interim_scope('6M2022', [quote, other]) == '6M2022'


def test_correction_retains_only_edits_grounded_in_their_own_packet():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_decision_context import edit_chart_context
    source = {key: BriefQuote(page=p, text='Original source paragraph for this exhibit.')
              for key, p in [('a', 2), ('b', 25)]}
    catalog = {key: dict(chart=[], displayed_interim='', source_pages=[page], issue='Check the source.')
               for key, page in [('one', 2), ('two', 25)]}
    def answer(messages, schema, **kwargs):
        edit = dict(decision='Monitor the conditions in the exhibit.', drivers=[dict(
            scope='Conditions', description='describes the disclosed conditions', passages=['a'])])
        return schema(one=edit, two=edit)
    edits = edit_chart_context(SimpleNamespace(generate_structured=answer),
        dict(one='Missing detail', two='Missing detail'), catalog,
        dict(one=dict(passages=['a']), two=dict(passages=['b'])), {}, source, [])
    assert list(edits) == ['one']


def test_context_correction_recovers_only_the_overlong_description():
    import json
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_decision_context import edit_chart_context
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    source = {'p': BriefQuote(page=2,text='Management reports slower collection and qualifies its assessment.')}
    original = dict(heading='Collection', decision='Monitor collections and allowances.',
        drivers=[dict(scope='Collection',description='Management reports ' + 'slower collection ' * 40,
                      passages=['p'])])
    def generate(messages,schema,**kwargs):
        if schema.__name__ == 'ChartDecisionContextEdits':
            usage = SimpleNamespace(finish_reason='stop',model_dump=lambda **kwargs:{})
            response = SimpleNamespace(text=json.dumps(dict(f=original)),usage=usage,attempts=[])
            raise LLMStructuredOutputError('Bounded response failed schema validation', response=response)
        assert schema.__name__ == 'ExhibitDriverDescriptions' and list(schema.model_fields) == ['edit_1']
        return schema(edit_1='Reports slower collection and qualifies the assessment.')
    edits = edit_chart_context(SimpleNamespace(generate_structured=generate),{'f':'Preserve qualifications.'},
        {'f':dict(chart=[],displayed_interim='',source_pages=[2],issue='Check the explanation.')},
        {'f':dict(passages=['p'])},{},source,[])
    assert edits['f'].heading == original['heading'] and edits['f'].decision == original['decision']
    assert edits['f'].drivers[0].passages == ['p']
    assert edits['f'].drivers[0].description == 'Reports slower collection and qualifies the assessment.'


def test_second_window_requires_an_original_cross_reference_and_its_own_full_literal():
    from adaptive_document_agent.agent.chart_decision_context import bind_comparison_scope
    from adaptive_document_agent.agent.reported_source_context import QualifiedSourceCopy
    first = BriefQuote(page=3,text='Sales for the six months ended June 30, 2022 were comparable to '
                       'the same period in 2023.')
    second = BriefQuote(page=5,text='The results for the six months ended June 30, 2023 were restated.')
    driver = QualifiedSourceCopy(scope='6M2022–6M2023', description='describes comparable interim sales.',
                                 quote=first)
    result = bind_comparison_scope(driver, {'a':first,'b':second})
    assert result.scope == 'the six months ended June 30, 2022 and the six months ended June 30, 2023'
    assert [(q.page,q.text) for q in result.continuation_quotes] == [(5,'six months ended June 30, 2023')]
    other = second.model_copy(update={'text':second.text.replace('June','July')})
    unresolved = bind_comparison_scope(driver, {'a':first,'b':other})
    assert unresolved.scope.endswith('the same period in 2023') and not unresolved.continuation_quotes
    dated = driver.model_copy(update=dict(scope='Sales', description='describes sales from the six months '
        'ended June 30, 2022 to the six months ended June 30, 2023.'))
    linked = bind_comparison_scope(dated, {'a':first,'b':second})
    assert linked.scope == dated.scope and linked.description == dated.description
    assert linked.continuation_quotes == result.continuation_quotes
    assert not bind_comparison_scope(dated, {'a':first,'b':other}).continuation_quotes
    separate = dated.model_copy(update={'description': dated.description.replace(' to the ', '; then the ')})
    assert not bind_comparison_scope(separate, {'a':first,'b':second}).continuation_quotes


def test_published_driver_citations_use_original_page_offsets():
    from adaptive_document_agent.agent.chart_passages import ExhibitPassages
    lead = 'Movement for the earlier interval.'
    offset = 'A partial offset arose in the later interval.'
    common = 'Repeated heading.'
    source = ExhibitPassages([dict(page=7, text='\n\n'.join((common, lead, offset, common))),
                              dict(page=9, text=offset)])
    assert source.keys_within_quote(dict(page=7, text=lead+'\n\n'+offset)) == ['p7.2', 'p7.3']
    assert source.keys_within_quote(dict(page=9, text=offset)) == ['p9.1']
    assert source.keys_within_quote(dict(page=7, text=common)) == []
    assert source.keys_within_quote(dict(page=7, text=lead+' '+offset)) == []


def test_correction_receives_new_source_paragraph_and_existing_qualification():
    import json
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_decision_context import edit_chart_context
    source={k:BriefQuote(page=p,text=t) for k,p,t in [
        ('a',8,'The earlier selected general source.'),('b',7,'The original table and its comparatives.'),
        ('c',7,'The movement reflects a restricted deposit and a change in inventories.'),
        ('d',34,'An additional source explains the counterexample.')]}
    catalog={'f':dict(chart=[],displayed_interim='',source_pages=[7],issue=['Review the change on page 34.'],
        old_page=dict(title='Assets', source_context=[dict(scope='Funding',description='describes the earlier qualification')]))}
    def respond(messages,schema,**kwargs):
        row=json.loads(messages[-1]['content'].split('\n',1)[1].rsplit('\n',1)[0])['f']
        assert set(row['passages'])==set(source)
        assert row['published_heading']=='Assets'
        assert row['published_context'][0]['scope']=='Funding'
        return schema(f=dict(heading='Restricted deposits', decision='Monitor the available funding.',drivers=[dict(scope='Funding',
            description='describes the change in inventories',passages=['c'])]))
    edits=edit_chart_context(SimpleNamespace(generate_structured=respond),{'f':'A driver is missing.'},
        catalog,{'f':dict(passages=['a'])},{},source,[])
    assert edits['f'].drivers[0].passages==['c']
    assert edits['f'].heading=='Restricted deposits'


def test_numeric_counterpoints_require_an_eligible_cell_from_the_same_table_and_keep_exact_labels():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_series_context import review_companions
    def cell(key, table, period, raw):
        return SimpleNamespace(id=key, table_id=table, period=period, raw_value=raw, value=float(raw),
            metric_original='Component share', unit='percent', currency=None, unit_scale=1,
            dimensions={}, category_dimensions={}, anomaly_notes=[], audited_status='unknown')
    rows = [cell('base','t','FY2022','32'), cell('a','t','9M2023','32.0'),
            cell('b','t','9M2024','31.5'), cell('foreign','other','9M2024','31.5'),
            cell('unsupported','t','9M2024','12.0')]
    result = SimpleNamespace(observations=rows)
    eligible = [dict(id=o.id,table_id=o.table_id) for o in rows if o.id!='unsupported']
    page = SimpleNamespace(companion_ids=[], message='')
    options, prior = review_companions(result, {'base'}, eligible, '32.0% and 31.5%, also 12.0%.', page, [])
    assert options == {'a':'Component share — 9M2023: 32.0%.', 'b':'Component share — 9M2024: 31.5%.'}
    assert prior == []
    named, prior = review_companions(result, {'base'}, eligible, 'Preserve the change in component share.', page, [])
    assert named == options and not prior
    unrelated, _ = review_companions(result, {'base'}, eligible, 'Check component shareholders.', page, [])
    assert not unrelated
    page.companion_ids, page.message = ['a','b'], options['a']
    _, prior = review_companions(result, {'base'}, eligible, 'Review the qualification.', page, [])
    assert prior == ['a']


def test_only_an_explicit_separate_display_choice_can_remove_matching_interim_counterpoints():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_series_context import interim_matches, revised_counterpoints
    from adaptive_document_agent.agent.chart_decision_context import ChartDecisionContext
    def obs(key, **kw):
        base = dict(table_id='t', period='5M2024', entity='A', currency='USD', unit='amount',
                    unit_scale=1000, audited_status='unaudited', raw_value='(30)', value=-30)
        return SimpleNamespace(id=key, **{**base, **kw})
    rows = [obs('interim'),obs('also'),obs('period',period='FY2024'),obs('sign',value=30),
            obs('currency',currency='EUR'),obs('audit',audited_status='unknown'),obs('other',table_id='u')]
    published = [row.id for row in rows[1:]]
    matches = interim_matches(SimpleNamespace(observations=rows),published,['interim'])
    assert matches == ['also']
    def edit(**kw):
        return ChartDecisionContext(decision='Confirm the assumptions.',drivers=[dict(
            scope='The business',description='describes a change in the market',passages=['a'])], **kw)
    assert revised_counterpoints(published,None,matches) == published
    assert revised_counterpoints(published,edit(),matches) == published
    assert revised_counterpoints(published,edit(counterpoint_rows=[]),matches) == published[1:]
    assert set(revised_counterpoints(published,edit(counterpoint_rows=['also']),matches)) == set(published)
