from types import SimpleNamespace

import pytest
from adaptive_document_agent.agent import omitted_exhibit


@pytest.mark.parametrize('reason,eligible', [
    ('Include finding_ab before the redundant chart.', {'finding_ab'}),
    ('No discussion of finding_abc.', set()),
    ('Include finding_b because of its coverage.', set()),
    ('Include finding_c.', set()),
])
def test_unwritten_replacement_requires_exact_reviewed_id_and_eligible_original_chart(monkeypatch, reason, eligible):
    ids = ['finding_ab', 'finding_b', 'finding_c']
    record = dict(chart_interpretation=True, selection=dict(decisions=[
        dict(insight_id=i, decision='include' if i == 'finding_b' else 'omit') for i in ids]))
    context = dict(findings=[dict(insight=dict(id=i), selectable=i != 'finding_c') for i in ids])
    monkeypatch.setattr(omitted_exhibit, 'native_exhibits', lambda *args: dict.fromkeys(ids, 'chart'))
    review = SimpleNamespace(omissions_accepted=False, omission_reason=reason)
    assert set(omitted_exhibit.named_exhibits(None, context, record, review)) == eligible
    review.omissions_accepted = True
    assert not omitted_exhibit.named_exhibits(None, context, record, review)


def test_replacement_authors_facts_and_wording_and_rebinds_only_the_incoming_page(monkeypatch):
    from copy import deepcopy
    from adaptive_document_agent.agent import retained_analysis
    from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
    from adaptive_document_agent.agent.retained_omission_repair import replacement_indexes
    from adaptive_document_agent.models import PipelineResult
    from tests.test_exhibit_evidence_budget import strict_gateway
    from tests.test_exhibit_numbered_subject import case

    c = case()
    result = PipelineResult.model_construct(**vars(c.result))
    iid = c.insight.id
    monkeypatch.setattr(retained_analysis, 'findings', lambda *a, **kw: {iid: (c.insight, c.primary, None)})
    gateway = strict_gateway(dict(f1=c.plan), dict(f1=c.wording))
    proposal = SimpleNamespace(include_id=iid, reason='Cover the access decision.')
    review = SimpleNamespace(omission_reason='The comparison needs the access trend.')
    context = dict(c.context, selection_capacity=4, findings=[
        dict(insight=dict(id='other')), *c.context['findings']])
    incoming, proof = omitted_exhibit.planned_replacement(
        gateway, result, context, proposal, review, SimpleNamespace(id='chart'))
    assert [u['operation'] for u in gateway.usage] == ['SelectedExhibitFacts', 'SelectedExhibitWording']
    assert result.validation_warnings == [] and context['selection_capacity'] == 4
    assert proof['fact_protocol'] == 2 and not proof['final_presentation_approval']
    assert incoming.page and proof['fact_bindings'][iid]['authorship']['wording'] == c.wording
    prior = dict(selection=dict(decisions=[dict(insight_id='old', page=dict(message='previous'))]),
                 fact_protocol=2, fact_bindings={'old':{}}, driver_periods={'old':[]},
                 approved_chart_ids={'old':'previous'}, review_source_notes={'old':[dict(page=8)]})
    before = deepcopy(prior)
    indexes = replacement_indexes(prior, proof, iid, 'old')
    assert prior == before and indexes['approved_chart_ids'] == {iid:'chart'}
    assert not indexes['review_source_notes']
    candidate = retained_analysis.RetainedAnalysisSelection.model_validate(proof['selection'])
    active = dict(prior, **indexes, selection=proof['selection'])
    displays = {iid:(result, c.primary)}
    assert set(restored_decisions(candidate, active, context, displays=displays)) == {iid}
    with pytest.raises(ValueError, match='detached'):
        restored_decisions(candidate, prior, context, displays=displays)
    c.page.text += '\n' + c.page.text
    with pytest.raises(ValueError):
        restored_decisions(candidate, active, context, displays=displays)


@pytest.mark.parametrize('defect', [None, 'outgoing', 'detached', 'incoming', 'period', 'protocol'])
def test_substitution_keeps_siblings_but_cannot_conceal_detached_evidence(defect):
    from adaptive_document_agent.agent.retained_omission_repair import replacement_indexes
    prior = dict(fact_protocol=2, selection=dict(decisions=[
        dict(insight_id=k, page={'title':k}) for k in ['old','kept']]),
        fact_bindings={'old':'a', 'kept':'b'}, driver_periods={'old':['week'], 'kept':['year']},
        repeated_display_evidence={'old':['amount']}, review_source_notes={'kept':[dict(page=1)]})
    source = dict(fact_protocol=2, fact_bindings={'new':'c','unrelated':'d'},
                  driver_periods={'new':['month']}, repeated_display_evidence={'new':['rate']})
    if defect == 'outgoing':
        del prior['fact_bindings']['old']
    elif defect == 'detached':
        prior['fact_bindings']['other'] = 'foreign'
    elif defect == 'incoming':
        del source['fact_bindings']['new']
    elif defect == 'period':
        del source['driver_periods']['new']
    elif defect == 'protocol':
        source.pop('fact_protocol')
    if defect:
        with pytest.raises(ValueError, match='detached'):
            replacement_indexes(prior, source, 'new', 'old')
        return
    assert replacement_indexes(prior, source, 'new', 'old') == dict(
        fact_bindings={'kept':'b','new':'c'}, driver_periods={'kept':['year'],'new':['month']},
        repeated_display_evidence={'new':['rate']}, review_source_notes={'kept':[dict(page=1)]})


@pytest.mark.parametrize('change', [
    None, 'link', 'owner', 'old_chart', 'new_chart', 'duplicate', 'other_slide', 'extra', 'detached', 'id',
])
def test_reviewed_brief_can_survive_only_one_exact_unlinked_native_chart(monkeypatch, change):
    from copy import deepcopy
    from adaptive_document_agent.agent import brief_reporting_resume as resume, chart_interpretation
    ns = SimpleNamespace
    first = ns(id='a', slide_type='analysis', insight_ids=['kept'], chart_ids=['primary'], message='Original')
    old = ns(id='b', slide_type='analysis', insight_ids=['old'], chart_ids=['earlier'])
    previous = ns(charts=[ns(id='primary'), ns(id='earlier')], presentation_plan=ns(slides=[first, old]))
    current = deepcopy(previous)
    new = ns(id='b', slide_type='analysis', insight_ids=['new'], chart_ids=['extra'])
    current.presentation_plan.slides[1] = new
    added = ns(id='extra', observation_ids=['x','y'])
    current.charts.append(deepcopy(added))
    brief = ns(items=[ns(analysis_slide_ids=['a'])])
    record = dict(fact_protocol=2, approved_chart_ids={'new':'extra'})
    replacement = dict(include_id='new', omit_id='old')
    monkeypatch.setattr(resume, 'selection_context', lambda r: {})
    monkeypatch.setattr(chart_interpretation, 'native_exhibits', lambda r,c: {'new':added})
    if change == 'link':
        brief.items[0].analysis_slide_ids.append('b')
    elif change == 'owner':
        new.insight_ids = ['unrelated']
    elif change == 'old_chart':
        current.charts[0].id = 'another'
    elif change == 'new_chart':
        current.charts[-1].observation_ids.reverse()
    elif change == 'duplicate':
        current.charts[-1].id = new.chart_ids[0] = record['approved_chart_ids']['new'] = 'primary'
    elif change == 'other_slide':
        current.presentation_plan.slides[0].message = 'Different'
    elif change == 'extra':
        current.charts.append(ns(id='another'))
    elif change == 'detached':
        record['approved_chart_ids'] = {}
    elif change == 'id':
        new.id = 'c'
    assert resume._unlinked_chart_replacement(previous, current, brief, record, replacement) == (change is None)
