"""Adversarial tests for graded reviews, evidence assignments and the physical budget."""
from types import SimpleNamespace as NS

from pptx import Presentation
import pytest

from adaptive_document_agent.agent.decision_disclosures import repair_major_findings
from adaptive_document_agent.models.decision import (
    DecisionAgenda, Exhibit, ReviewFinding, SemanticReview, DecisionDraft,
)
from adaptive_document_agent.services.decision_compiler import compile_record, approved_record, restore
from adaptive_document_agent.services.decision_evidence import (
    catalogue, checked_edition, digest, require_review, _cell_matches, Series,
)
from adaptive_document_agent.services.decision_review import matrix_groups, check_links
from adaptive_document_agent.services.decision_render import _matrix, _table
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH, _base_slide
from tests.test_body_data_index_v134 import roundtrip
from tests.test_decision_edition import proposal, evidence
from tests.test_decision_compiler import source


@pytest.fixture
def agenda(monkeypatch):
    monkeypatch.setattr('adaptive_document_agent.services.compact_evidence.archive',lambda result: [])
    monkeypatch.setattr('adaptive_document_agent.services.presentation_language.resolve_language',
                        lambda profile:NS(language='English'))
    data, draft = source(), proposal()
    draft.pages[0].points[0].text='Check [[o0-1]].'
    draft.pages[0].points[0].context_pages=[1]
    for p in draft.pages[0].points:
        p.exhibit=None
        p.supporting_series=[1]
    focus=DecisionAgenda(relevant=True,open_questions=[],
        priorities=[dict(question='Cost base',pages=[1],quote_values=True)],
        disclosures=[dict(topic='Material cost',series=[1,3],references=['o0-1'])],
        topics=[dict(topic='Cost trends',level='P0',source_pages=[1],disclosures=[1],rationale='Earnings sensitivity'),
                dict(topic='Market',level='P2',source_pages=[],disclosures=[],rationale='No comparable data')])
    return data,draft,focus


def compile_agenda(data,draft,focus):
    return compile_record(data,draft,catalogue(data),[1],focus=focus)


def verdict(severity):
    return SemanticReview(accepted=True,evidence_supported=True,coverage_complete=True,
        language_correct=True,supported_exhibits=[1],assessment='The source measures were checked.',
        findings=[ReviewFinding(category='analysis',severity=severity,authored_pages=[1],
            physical_sources=[1],problem='Explain the implication.',decision_effect='Sensitivity to costs.',
            correction='Tighten wording.')])


@pytest.mark.parametrize('severity',['minor','suggestion'])
def test_record_advice_without_overriding_valid_decision(agenda,severity):
    data,draft,focus=agenda
    saved=compile_agenda(*agenda)
    assert saved['record']['audit']['counts']['authored']==2
    assert saved['record']['audit']['counts']['total']==4
    assert saved['record']['audit']['points']['1.1']['exhibit']==1
    data.decision_edition=approved_record(data,saved,verdict(severity))
    assert checked_edition(data)[0].pages[0].points[0].exhibit==1
    assert data.decision_edition['review']['findings'][0]['severity']==severity


@pytest.mark.parametrize('severity',['critical','major'])
def test_blocker_overrules_positive_flags(agenda,severity):
    data,draft,focus=agenda
    with pytest.raises(ValueError,match='rejected'):
        approved_record(data,compile_agenda(*agenda),verdict(severity))


@pytest.mark.parametrize('problem',['page','evidence','missing','source','category','coverage','refusal'])
def test_unfounded_review_cannot_grant_approval(agenda,problem):
    data,draft,focus=agenda
    review=verdict('minor')
    if problem=='coverage':
        review.coverage_complete=False
    if problem=='refusal':
        review.accepted=False
    if problem=='page':
        review.findings[0].authored_pages=[14]
    if problem=='evidence':
        review.evidence_supported=False
    if problem=='source':
        review.findings[0].physical_sources=[77]
    if problem=='missing':
        review.findings[0].severity='major'
        review.findings[0].physical_sources=[]
    if problem=='category':
        with pytest.raises(ValueError):
            ReviewFinding.model_validate(dict(review.findings[0].model_dump(),category='page_count'))
        return
    with pytest.raises(ValueError):
        require_review(draft,review,pages=[1])


def test_material_omission_and_unsupported_qualitative_topic(agenda):
    data,draft,focus=agenda
    focus.topics[0].source_pages=[1,2]
    data.document.pages.append(NS(page_number=2,text='Other disclosures',tables=[]))
    with pytest.raises(ValueError,match='Missing required'):
        compile_record(data,draft,catalogue(data),[1,2],focus=focus)
    focus.topics[0].level='P2'
    with pytest.raises(ValueError,match='essential'):
        DecisionAgenda.model_validate(focus.model_dump())


@pytest.mark.parametrize('change',['swap','missing','unresolved','number','badraw','stale','count'])
def test_compile_and_restore_do_not_trust_links_or_counts(agenda,change):
    data,draft,focus=agenda
    p=draft.pages[0].points[1]
    if change=='swap':
        p.supporting_series=[2]
    if change=='missing':
        p.supporting_series=[]
        p.exhibit=1
    if change=='unresolved':
        p.exhibit=2
    if change=='number':
        p.text='Unsupported 2027 claim.'
    if change=='badraw':
        data.document.pages[0].tables[0].rows[0].cells[1]='123'
    with pytest.raises(ValueError):
        if change in ('stale','count'):
            saved=compile_agenda(*agenda)
            if change=='count':
                saved['record']['audit']['counts']['authored']=14
            else:
                saved['record']['audit']['points']['1.1']['series']=[2]
            saved['checksum']=digest(saved['record'])
            restore(data,saved)
        else:
            compile_agenda(*agenda)


def test_native_count_requires_agreeing_headers_and_units():
    data=evidence()
    table=data.document.pages[0].tables[0]
    table.column_types=['label','amount','count','amount','amount']
    obs=data.observations[1]
    obs.currency=None
    obs.unit=obs.unit_family=obs.semantic_type='count'
    obs.unit_scale=1
    obs.value=120
    obs.raw_unit=None
    obs.display_unit='units'
    obs.dimensions['column_role']='count'
    table.headers[2]=obs.evidence[0].column_label=obs.metric_original
    assert _cell_matches(obs,table)
    table.column_types[2]='percentage'
    assert not _cell_matches(obs,table)
    table.column_types[2]='count'
    obs.display_unit=None
    assert not _cell_matches(obs,table)


def test_matrix_keeps_comparable_categories_and_raw_signed_cells():
    data=evidence()
    rows=catalogue(data)
    for i in (1,3):
        rows[i+6]=Series(i+6,tuple(x.model_copy(update={'raw_unit':'units','unit':'count'}) for x in rows[i].observations))
    matrix=Exhibit(layout='matrix',title='Volume and revenue',takeaway='Two periods',implication='Test volume',
        measures=[dict(label=f'{label} | {metric}',series=key+offset)
                  for label,key in [('A',1),('B',3)] for metric,offset in [('Revenue',0),('Volume',6)]])
    values=_matrix(matrix,rows,False)
    assert len(values)==3 and values[2]==['B','(110)','120','(110)','120']
    deck=Presentation(BUNDLED_TEMPLATE_PATH)
    slide=_base_slide(deck,matrix.title,matrix.takeaway)
    _table(slide,matrix,rows,1.55,5.8,False)
    table=next(s.table for s in roundtrip(deck).slides[-1].shapes if s.has_table)
    assert [[c.text for c in r.cells] for r in table.rows]==values
    matrix.measures[1].series=9
    with pytest.raises(ValueError,match='mixes source'):
        matrix_groups(matrix,rows)


def test_only_scoped_explicit_repair_can_request_an_edit(monkeypatch,agenda):
    data,draft,focus=agenda
    parent=compile_agenda(*agenda)
    review=verdict('major')
    review.accepted=False
    archived=dict(operation='SemanticReview',source_sha256='doc',parent=parent['checksum'],
                  proposal=review.model_dump())
    calls=[]
    def edit(gateway,schema,task,packet):
        calls.append(schema.__name__)
        assert packet['affected']==[1]
        return schema(points=[dict(page=1,point=2,replacement=dict(heading='Costs',
                      text='Review cost sensitivity.',supporting_series=[1]))],exhibits=[])
    monkeypatch.setattr('adaptive_document_agent.agent.decision_edition._ask',edit)
    with pytest.raises(ValueError,match='paired'):
        repair_major_findings(None,data,parent,dict(archived,parent='stale'))
    new=repair_major_findings(None,data,parent,archived)
    assert calls==['ScopedRepair']
    assert new['record']['review'] is None
    assert new['record']['draft']['pages'][1]==parent['record']['draft']['pages'][1]
    assert new['record']['draft']['pages'][0]['points'][1]['text']=='Review cost sensitivity.'
