"""Narrative and panel assignment, before invoking any language provider."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.decision_storyboard import (
    assignments, commitments, outline_schema, project_draft, writing_schema,
)


def packet():
    return dict(preflight=dict(topics=[
        dict(level='P0',disclosures=[1],source_pages=[8]),
        dict(level='P1',disclosures=[2],source_pages=[7])],
        disclosures=[dict(topic='Funding'),dict(topic='Limits')]),
        required_evidence=[dict(disclosure=1,tokens=[['[[p8q6]]',8,'60%']]),
            dict(disclosure=2,eligible_passages=['p7b2'])],
        panels=[dict(panel=1,layout='table',measures=[
            dict(series=k,label=f'Metric {k}',mark='bar') for k in (1,2)])])


def example():
    data = packet()
    needs = commitments(data)
    schema, sections, names = outline_schema(needs,data['panels'],dict(authorable_pages=3))
    schema.wire_schema()
    plan = schema(d1=dict(section='s2',points=2,purpose='Funding exposure'),
                  d2=dict(section='s2',points=1,purpose='Downside'),
                  order=['s1','p1','s2'],introduction_after=1,thesis='Uncertain funding')
    return plan,sections,names,needs


def test_preflight_changes_or_oversubscribed_sections_stop_the_writer():
    plan,sections,names,needs = example()
    with pytest.raises(ValueError,match='each|Each'):
        assignments(plan.model_copy(update=dict(order=['p1','p1','s1'])),sections,names,needs)
    plan.d1.points = 4
    with pytest.raises(ValueError,match='four'):
        assignments(plan,sections,names,needs)
    with pytest.raises(ValueError,match='Insufficient'):
        outline_schema(needs,packet()['panels'],dict(authorable_pages=1))


def test_every_disclosure_has_a_visible_slot_and_no_notes_can_take_its_place():
    plan,sections,names,needs = example()
    groups = assignments(plan,sections,names,needs)
    panels = packet()['panels']
    schema = writing_schema(groups,panels)
    schema.wire_schema()
    point = dict(heading='Caution',text='Terms could change.',exhibit=None,context_pages=[7],
                 supporting_series=[],passages=[])
    base = dict(title='Funding could change',takeaway='A limited buffer')
    content = dict(subject='Backing',s1=dict(**base,points=[point]),
        p1=dict(**base,implication='Read the cash figures.',context_pages=[]),
        s2=dict(**base,d1=[dict(point,context_pages=[8],text='Use equals [[p8q6]].'),point],
                d2=[dict(point,passages=[dict(disclosure=2,passage='p7b2')])],other=[]),
        coverage=['[[p8q6]] and p7b2'])
    draft = project_draft(schema.model_validate(content),plan,groups,panels)
    assert [p.layout for p in draft.pages] == ['narrative','table','narrative']
    assert draft.pages[2].points[0].text == 'Use equals [[p8q6]].'
    assert draft.pages[2].points[2].passages[0].passage == 'p7b2'
    for key in ('d1','d2'):
        missing = deepcopy(content)
        missing['s2'][key][0] = point
        with pytest.raises(ValueError,match=f'Missing {key}'):
            project_draft(schema.model_validate(missing),plan,groups,panels)


def test_review_uses_only_explicit_ids_and_limits_correction_to_affected_pages():
    from adaptive_document_agent.agent.decision_story_correction import (
        inspect_sections, _repair_schema, _scope,
    )
    plan,sections,names,needs = example()
    groups = assignments(plan,sections,names,needs)
    inputs = dict(**packet(),language='English',dates_by_page={},
        references=dict(cells=[],prose_by_page={8:[['p8q6','60%']]}),
        additional_context={7:'Conditional approval',8:'Share 60%',9:'Outside correction.'},
        source_paragraphs={'p7b2':dict(page=7,text='Conditional approval')})
    point = dict(text='Check conditions.',context_pages=[9],passages=[],supporting_series=[])
    data = dict(s1=dict(points=[point]),s2=dict(
        d1=[dict(point,text='Use [[p8q6]].',context_pages=[])],
        d2=[dict(point,context_pages=[],passages=[dict(disclosure=2,passage='p7b2')])]))
    assert not inspect_sections(data,groups,inputs)
    assert data['s2']['d1'][0]['context_pages']==[8] and data['s2']['d2'][0]['context_pages']==[7]
    changed = data['s2']['d1'][0]
    changed.update(text='Use $[[p8q6]].',context_pages=[])
    assert 'currency' in inspect_sections(data,groups,inputs)['s2'][0]
    changed.update(text='Use [[invalid]].',context_pages=[])
    issues = inspect_sections(data,groups,inputs)
    assert list(issues)==['s2'] and not changed['context_pages']
    assert issues['s2'][-1]['missing_source_pages']==[8]
    assert _repair_schema(groups,issues).wire_schema()['required']==['s2']
    scope = _scope(data,groups,issues,inputs)
    assert set(scope['physical_pages'])=={7,8} and list(scope['previous'])==['s2']
