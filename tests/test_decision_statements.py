"""Cash flow tables and independent material-omission checks."""
from copy import deepcopy
import json

import pytest
from pptx import Presentation

from adaptive_document_agent.agent.decision_disclosures import ScopedPatch, revise_disclosures
from adaptive_document_agent.models.decision import Exhibit
from adaptive_document_agent.services.decision_evidence import Series,catalogue,digest,check_plan
from adaptive_document_agent.services.decision_statements import statement
from adaptive_document_agent.services.decision_render import _matrix,_table
from adaptive_document_agent.services.decision_compiler import restore
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH,_base_slide
from tests.test_body_data_index_v134 import roundtrip
from tests.test_decision_review import agenda,compile_agenda,verdict
from tests.test_decision_edition import evidence,proposal


def sparse():
    data=evidence()
    rows=catalogue(data)
    table=rows[1].table
    table.column_periods[3]='FY2024'
    table.column_types=['label']+['amount']*4
    table.column_currencies=[None]+['USD']*4
    table.column_scales=[None]+[1000]*4
    for o in data.observations:
        o.dimensions['column_role']='amount'
    values=[*rows[1].observations, rows[2].observations[0].model_copy(
        update=dict(period='FY2024',period_type='fiscal_year'))]
    table.rows[1].cells[3]='–'
    rows[1]=Series(1,tuple(values),table)
    exhibit=Exhibit(layout='statement',title='Investing cash flows',takeaway='Check liquidity',
        implication='The total includes both flows.',
        measures=[dict(series=3,label='Purchases'),dict(series=1,label='Redemptions')])
    return data,exhibit,rows


def test_raw_dash_survives_first_row_shorter_than_full_window():
    data,ex,rows=sparse()
    view=statement(ex,rows)
    assert view['periods']==['FY2022','FY2023','FY2024']
    proof,=view['rows'][0]['dashes']
    assert proof['raw']=='–' and proof['column']==3 and proof['row']==1
    assert proof['period']=='FY2024' and proof['page']==1 and proof['table']=='t'
    assert len(rows[3].observations)==2
    deck=Presentation(BUNDLED_TEMPLATE_PATH)
    slide=_base_slide(deck,ex.title,ex.takeaway)
    _table(slide,ex,rows,1.55,5.8,False)
    table=next(s.table for s in roundtrip(deck).slides[-1].shapes if s.has_table)
    matrix=[[c.text for c in r.cells] for r in table.rows]
    assert matrix==_matrix(ex,rows,False) and matrix[1][-1]=='–' and matrix[2][-1]=='80'
    ex.layout='table'
    draft=proposal()
    draft.pages.append(ex)
    with pytest.raises(ValueError,match='mixes'):
        check_plan(data,draft,rows,[1])


@pytest.mark.parametrize('defect',['blank','zero','omitted','scale','period','currency','unit','role','scope','unresolved'])
def test_no_fabricated_cells_or_cross_period_fill(defect):
    _,ex,rows=sparse()
    t=rows[3].table
    if defect in ('blank','zero','omitted'):
        t.rows[1].cells[3]={'blank':'','zero':'0','omitted':'80'}[defect]
    if defect=='scale':
        t.column_scales[3]=1
    if defect=='currency':
        t.column_currencies[3]='HKD'
    if defect=='role':
        t.column_types[3]='percentage'
    if defect=='unresolved':
        t.rows[1].alignment_status='unresolved'
    if defect=='period':
        t.column_periods[4]='FY2024'
    if defect=='unit':
        rows[3].observations[0].unit_scale=1
    if defect=='scope':
        rows[3].observations[0].entity='Elsewhere'
    with pytest.raises(ValueError):
        statement(ex,rows)


def correction(agenda):
    data,draft,focus=agenda
    data.document.pages[0].text='Source USD15'
    parent=compile_agenda(*agenda)
    review=verdict('major')
    review.accepted=False
    review.findings[0].category='material_omission'
    patch=ScopedPatch(parent=parent['checksum'],verdict=digest(review.model_dump()),
        additions=[dict(finding=1,topic=1,evidence=dict(topic='Sales',series=[],references=['p1q7']))],
        points=[dict(page=1,point=2,replacement=dict(heading='Sales',text='Sales USD15.',context_pages=[1]))],
        exhibits=[])
    return data,parent,review,patch


def test_additions_survive_reflow_and_keep_parent_unapproved(agenda):
    data,parent,review,patch=correction(agenda)
    untouched=deepcopy(parent)
    revised=revise_disclosures(data,parent,review,patch)
    _,_,record=restore(data,json.loads(json.dumps(revised)))
    assert record['review'] is None and parent==untouched
    assert record['focus']['topics'][0]['disclosures']==[1,2]
    assert record['disclosure_locations'][-1]['points']=={'p1q7':['1.2']}


@pytest.mark.parametrize('defect',['missing','wrong_finding','wrong_topic','unread','unbound','existing','unrelated'])
def test_cannot_claim_an_omission_is_resolved_by_wording(agenda,defect):
    data,parent,review,patch=correction(agenda)
    if defect=='missing':
        patch.additions=[]
    if defect=='wrong_finding':
        patch.additions[0].finding=2
    if defect=='wrong_topic':
        patch.additions[0].topic=3
    if defect=='unread':
        review.findings[0].physical_sources=[45]
    if defect=='unrelated':
        review.findings[0].authored_pages=[2]
    if defect=='unbound':
        patch.points[0].replacement.text='The omitted evidence matters.'
    if defect=='existing':
        patch.points[0].replacement.text='Again [[o0-1]].'
        patch.additions[0].evidence.references=['o0-1']
    patch.verdict=digest(review.model_dump())
    with pytest.raises(ValueError):
        revise_disclosures(data,parent,review,patch)


def test_every_omission_requires_a_bound_addition(agenda):
    data,parent,review,patch=correction(agenda)
    review.findings.append(review.findings[0].model_copy(update={'authored_pages':[2]}))
    patch.verdict=digest(review.model_dump())
    with pytest.raises(ValueError,match='Each major'):
        revise_disclosures(data,parent,review,patch)
    patch.additions.append(dict(finding=2,topic=1,evidence=dict(
        topic='Additional comparison',series=[5],references=[])))
    original=deepcopy(parent['record']['draft']['pages'][1])
    original['measures'].append(dict(series=5,label='Other'))
    patch.exhibits.append(dict(page=2,replacement=original))
    patch=ScopedPatch.model_validate(patch.model_dump(warnings=False))
    revised=revise_disclosures(data,parent,review,patch)
    _,_,record=restore(data,revised)
    assert record['focus']['topics'][0]['disclosures']==[1,2,3]
    assert record['disclosure_locations'][2]['exhibits']=={'5':[2]}
