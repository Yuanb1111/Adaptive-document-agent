"""Source-bound reconciliation and retrieval of evidence after an independent rejection."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest
from pptx import Presentation

from adaptive_document_agent.agent.decision_disclosures import revise_disclosures, repair_major_findings
from adaptive_document_agent.models.decision import Exhibit
from adaptive_document_agent.services.decision_compiler import restore
from adaptive_document_agent.services.decision_evidence import catalogue,digest,require_review,source_amount
from adaptive_document_agent.services.decision_statements import statement
from adaptive_document_agent.services.decision_reconciliation import sparse_options
from adaptive_document_agent.services.decision_render import _matrix,_table
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH,_base_slide
from tests.test_body_data_index_v134 import roundtrip
from tests.test_decision_edition import evidence
from tests.test_decision_review import agenda
from tests.test_decision_statements import correction


def sample():
    doc = evidence()
    table = doc.document.pages[0].tables[0]
    prototype,cell = table.rows[0],doc.observations[0]
    table.rows,doc.observations = [],[]
    table.column_periods = [None,'FY2022','FY2023']
    table.column_types = ['label','amount','amount']
    table.column_currencies = [None,'USD','USD']
    table.column_scales = [None,1000,1000]
    data = [('Sales','400','600'),('Loss','(100)','(120)'),('Charges','10','20'),
            ('One-off',None,None),('costs','–','50'),('Adjusted loss','(90)','(50)'),
            ('Loss margin','(25.0)','(20.0)'),('Adjusted margin','(22.5)','(8.3)')]
    for i,row in enumerate(data):
        source = deepcopy(prototype)
        source.cells = list(row)
        table.rows.append(source)
        for j,raw in enumerate(row[1:],1):
            if raw in (None,'–'):
                continue
            o = cell.model_copy(deep=True)
            o.id,o.row_id,o.column_id = f'c{i}-{j}',i,j
            o.raw_value,o.period = raw,table.column_periods[j]
            o.metric_original = 'One-off' if i in (4,5) else row[0]
            o.evidence[0].text,o.evidence[0].row_label,o.evidence[0].column_label = raw,row[0],table.headers[j]
            o.dimensions['column_role']='amount'
            if i>=6:
                o.unit,o.unit_scale,o.raw_unit,o.currency = 'percent',1,'%',None
            o.value=float(source_amount(raw))*o.unit_scale
            doc.observations.append(o)
    rows = catalogue(doc)
    ex = Exhibit(layout='statement',title='Earnings',takeaway='Losses diverge.',
                 implication='Reconcile costs.',
                 measures=[dict(series=k,label=s.source_label) for k,s in rows.items()],
                 reconciliation=dict(reported=2,adjusted=4,denominator=1,adjustments=[3],
                     reported_rate=5,adjusted_rate=6,additional=[dict(observation='c4-2',label='One-off costs')]))
    return ex,rows


def test_actual_label_beats_stale_descriptor_and_preserves_the_singleton():
    ex,rows=sample()
    before=deepcopy(rows[4].record())
    assert len(rows)==6 and not sparse_options(rows,{2})
    only,=sparse_options(rows,{1})
    assert only['observation']=='c4-2'
    proof=statement(ex,rows)['rows']
    assert proof[3]['preceding_label']=='One-off' and proof[3]['source_label']=='costs'
    assert proof[3]['cell']['raw_value']=='50' and proof[3]['values']==['–','50']
    assert proof[4]['source_label']=='Adjusted loss' and proof[4]['extracted_metric']=='One-off'
    deck=Presentation(BUNDLED_TEMPLATE_PATH)
    slide=_base_slide(deck,ex.title,ex.takeaway)
    _table(slide,ex,rows,1.55,5.8,False)
    table=next(s.table for s in roundtrip(deck).slides[-1].shapes if s.has_table)
    matrix=[[c.text for c in r.cells] for r in table.rows]
    assert matrix==_matrix(ex,rows,False) and matrix[4][-2:]==['–','50']
    assert matrix[-1][-1]=='(8.3)' and rows[4].record()==before
    assert Exhibit.model_validate_json(ex.model_dump_json())==ex


@pytest.mark.parametrize('problem',[
    'wrong_sign','incorrect_rate','swapped','missing','double','duplicate_label','unknown','other_page',
    'scope','currency','period','wrong_unit','zero','empty','unresolved','extra_count','layout'])
def test_incomplete_or_unbalanced_reconciliations_fail_closed(problem):
    ex,rows=sample()
    spec=ex.reconciliation
    t=rows[1].table
    if problem in ('wrong_sign','incorrect_rate'):
        s,raw=(3,'(20)') if problem=='wrong_sign' else (6,'(8.4)')
        o=rows[s].observations[1]
        t.rows[o.row_id].cells[2]=o.raw_value=o.evidence[0].text=raw
        o.value=float(source_amount(raw))*o.unit_scale
    if problem=='swapped':
        spec.reported_rate,spec.adjusted_rate=spec.adjusted_rate,spec.reported_rate
    if problem=='missing':
        spec.additional=[]
    if problem=='double':
        spec.additional.append(spec.additional[0].model_copy(update=dict(label='Duplicate')))
    if problem=='duplicate_label':
        spec.additional[0].label='Sales'
    if problem=='unknown':
        spec.additional[0].observation='c4-1'
    if problem=='other_page':
        t.rows[4].page=3
    if problem=='scope':
        rows[5].observations[0].entity='Other'
    if problem=='currency':
        rows[2].observations[1].currency='EUR'
    if problem=='period':
        rows[4].observations[0].period='FY2010'
    if problem=='wrong_unit':
        spec.reported,spec.reported_rate=spec.reported_rate,spec.reported
    if problem in ('zero','empty'):
        t.rows[4].cells[1]='0' if problem=='zero' else None
    if problem=='unresolved':
        t.rows[4].alignment_status='ambiguous'
    if problem=='extra_count':
        spec.additional*=5
    if problem=='layout':
        ex.layout='table'
    with pytest.raises(ValueError):
        statement(Exhibit.model_validate(ex.model_dump()),rows)


def amended(agenda):
    data,parent,review,patch=correction(agenda)
    data.document.pages.append(NS(page_number=2,text='Source USD28',tables=[]))
    review.findings[0].physical_sources=[2]
    patch.verdict=digest(review.model_dump())
    patch.additions[0].evidence.references=['p2q7']
    patch.points[0].replacement.context_pages=[2]
    patch.points[0].replacement.text='Sales [[p2q7]].'
    return data,parent,review,patch


def test_retrieval_only_for_bound_revision_not_retroactive_approval(agenda,monkeypatch):
    data,parent,review,patch=amended(agenda)
    draft,_,_=restore(data,parent)
    with pytest.raises(ValueError,match='unread'):
        require_review(draft,review,pages=[1])
    def edit(gateway,schema,task,packet):
        assert packet['newly_retrieved']==[2] and packet['physical_pages'][2]=='Source USD28'
        return schema(points=patch.points,exhibits=[],additions=patch.additions)
    monkeypatch.setattr('adaptive_document_agent.agent.decision_edition._ask',edit)
    archived=dict(operation='SemanticReview',source_sha256='doc',parent=parent['checksum'],
                  proposal=review.model_dump())
    new=repair_major_findings(None,data,parent,archived)
    _,_,record=restore(data,new)
    assert parent['record']['pages']==[1] and record['pages']==[1,2] and record['review'] is None
    assert record['focus']['topics'][0]['source_pages']==[1,2]
    assert record['numeric_bindings']['1.2']['cells'][0]['page']==2


@pytest.mark.parametrize('problem',['foreign','blank','unbound','duplicate','stale','other_category'])
def test_reviewer_hint_alone_is_never_new_evidence(agenda,problem):
    data,parent,review,patch=amended(agenda)
    f=review.findings[0]
    if problem=='foreign':
        f.physical_sources=[99]
    if problem=='blank':
        data.document.pages[-1].text=' '
    if problem=='unbound':
        data.document.pages.append(NS(page_number=3,text='Other source',tables=[]))
        f.physical_sources.append(3)
    if problem=='duplicate':
        f.physical_sources=[2,2]
    if problem=='other_category':
        f.category='evidence'
        patch.additions=[]
    if problem=='stale':
        patch.parent='old'
    patch.verdict=digest(review.model_dump())
    with pytest.raises(ValueError):
        revise_disclosures(data,parent,review,patch)
