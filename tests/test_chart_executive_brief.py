from adaptive_document_agent.agent.chart_executive_brief import sentence_facts


def test_source_fact_keeps_fraction_and_its_population_without_clipped_sentences():
    original = 'Holding context. Of all ending inventory, 87.2% was used. A subset had a distinct outcome.'
    blocks = {'b': {'page': 1, 'text': original},
              'truncated': {'page': 1, 'text': 'inventory, 87.2% was used. A subset had a distinct outcome.'}}
    assert sentence_facts(blocks, {1:original}) == {
        's1': {'proof':'b','text':'Of all ending inventory, 87.2% was used.'}}


def test_rejected_item_is_rechecked_with_unchanged_sibling(monkeypatch):
    from types import SimpleNamespace
    from adaptive_document_agent.agent import chart_executive_brief as module
    from adaptive_document_agent.models.executive_brief import BriefQuote, ExecutiveBriefItem, ExecutiveBrief
    import adaptive_document_agent.services.executive_brief as service
    source=BriefQuote(page=1,text='Literal reported evidence.')
    accepted=ExecutiveBriefItem(label='Funding',text='Funding depends on collections.',evidence=[source])
    rejected=accepted.model_copy(update={'label':'Exposure','text':'A different risk.'})
    revised=rejected.model_copy(update={'text':'A condition tied to the original source.'})
    original=ExecutiveBrief(items=[accepted,rejected])
    monkeypatch.setattr(service,'validate_executive_brief',lambda *args,**kwargs:[])
    def patch(gateway,result,payload,*,previous,issues,cancelled):
        assert previous==original and issues=={1:['Attribute the risk.']}
        return previous.model_copy(update={'items':[accepted,revised]})
    monkeypatch.setattr(module,'chart_brief_candidate',patch)
    checked=[]
    def independent(brief):
        checked.append(brief)
        return {1:['Attribute the risk.']} if brief.items[1]==rejected else {}
    final=module.reviewed_chart_brief(None,SimpleNamespace(),{}, {}, [], independent, candidate=original)
    assert checked==[original,final] and final.items==[accepted,revised]


def test_a_source_only_delta_requires_matching_direction_and_the_exact_source_amount():
    from adaptive_document_agent.agent.brief_meaning_review import MeaningComparison, comparison_errors
    from adaptive_document_agent.models.executive_brief import BriefQuote, ExecutiveBriefItem
    proof='The decrease in inventories of RMB351.7 million primarily reflected seasonality.'
    item=ExecutiveBriefItem(label='Cash generation', text='The latest period benefited from seasonal inventory reductions.',
                            evidence=[BriefQuote(page=1,text=proof)])
    comparison=MeaningComparison(claim='seasonal inventory reductions', comparison_kind='reported_delta',
            direction='decrease',source_direction='decrease',delta_value='RMB351.7 million',
            delta_context=proof,delta_quote=proof)
    assert comparison_errors(comparison,item)==[]
    assert comparison_errors(comparison.model_copy(update={'delta_value':'RMB357.1 million'}),item)
    assert comparison_errors(comparison,item.model_copy(update={'text':item.text+' The decrease was 12%.'}))
    assert comparison_errors(comparison.model_copy(update={'source_direction':'increase'}),item)
