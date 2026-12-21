"""Qualitative page/paragraph evidence stays separate from financial bindings."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS

import pytest
from pptx import Presentation

from adaptive_document_agent.models.decision import (
    DecisionAgenda, Disclosure, PassageLink, QualitativeDisclosure,
)
from adaptive_document_agent.services.decision_agenda import (
    agenda_checkpoint, migrate_agenda, restore_agenda, writer_inputs,
)
from adaptive_document_agent.services.decision_compiler import compile_record, restore, approved_record
from adaptive_document_agent.services.decision_evidence import catalogue, checked_edition, digest
from adaptive_document_agent.services.decision_passages import passage_directory, passage_notes
from adaptive_document_agent.services.decision_render import _narrative
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH
from tests.test_body_data_index_v134 import roundtrip
from tests.test_decision_review import agenda, verdict


@pytest.fixture
def mixed(agenda):
    data,draft,financial=agenda
    paragraph='A covered entity must obtain a license. The overview does not establish compliance.'
    data.document.pages.append(NS(page_number=2,text='Overview\n'+paragraph,tables=[],
                                  text_blocks=[dict(block_number=12,text=paragraph)]))
    body=financial.model_dump()
    body['priorities'].append(dict(question='Which rules apply?',pages=[2],quote_values=False))
    body['topics'].append(dict(topic='Licensing duties',level='P1',rationale='Availability of rights',
                               disclosures=[2],source_pages=[2]))
    body['disclosures'].append(dict(kind='qualitative',topic='Licensing',source_pages=[2]))
    focus=DecisionAgenda.model_validate(body)
    p=draft.pages[0].points[1]
    p.text='Check licensing. The text does not establish compliance.'
    p.context_pages=[2]
    p.supporting_series=[]
    p.passages=[PassageLink(disclosure=2,passage='p2b12')]
    return data,draft,focus


def compile_mixed(data,draft,focus):
    return compile_record(data,draft,catalogue(data),[1,2],focus=focus)


def test_independent_bindings_survive_native_and_json_roundtrips(mixed):
    data,draft,focus=mixed
    compiled=json.loads(json.dumps(compile_mixed(*mixed)))
    original,rows,record=restore(data,compiled)
    assert set(record['numeric_bindings'])=={'1.1'}
    assert set(record['qualitative_bindings'])=={'1.2'}
    assert record['disclosure_locations'][1]['points']=={'p2b12':['1.2']}
    witness=record['qualitative_bindings']['1.2'][0]
    assert witness['quote'] in data.document.pages[1].text
    data.decision_edition=approved_record(data,compiled,verdict('suggestion'))
    assert checked_edition(data)[0]==original
    data.presentation_export_trace=[]
    data.charts=[]
    data.profile.source_coverage=None
    deck=Presentation(BUNDLED_TEMPLATE_PATH)
    _narrative(deck,data,1,original.pages[0],original,rows,[])
    slide=roundtrip(deck).slides[-1]
    assert all(line in slide.notes_slide.notes_text_frame.text for line in passage_notes(record,1))
    assert 'p2b12' in slide.notes_slide.notes_text_frame.text
    assert not any('p2b12' in s.text for s in slide.shapes if s.has_text_frame)


@pytest.mark.parametrize('defect',['no_paragraph','wrong_block','wrong_page','wrong_topic',
                                   'extra_number','bare_cell','duplicate','missing_text','tampered_block'])
def test_reject_unsupported_qualitative_statements(mixed,defect):
    data,draft,focus=mixed
    p=draft.pages[0].points[1]
    if defect=='no_paragraph':
        p.passages=[]
    if defect=='wrong_block':
        p.passages[0].passage='p2b13'
    if defect=='wrong_page':
        p.context_pages=[1]
        draft.pages[0].points[0].context_pages.append(2)
    if defect=='wrong_topic':
        p.passages[0].disclosure=1
    if defect=='extra_number':
        p.text+=' The fee is USD99.'
    if defect=='bare_cell':
        p.context_pages.append(1)
        p.text='[[o0-1]]'
    if defect=='duplicate':
        p.passages*=2
    if defect=='missing_text':
        data.document.pages[1].text=''
    if defect=='tampered_block':
        data.document.pages[1].text_blocks[0]['text']='Conditions satisfied.'
    with pytest.raises(ValueError):
        compile_mixed(*mixed)


def test_pure_text_does_not_credit_a_numeric_priority(mixed):
    data,draft,focus=mixed
    focus.priorities[1].quote_values=True
    with pytest.raises(ValueError,match='numeric priority'):
        writer_inputs(data,catalogue(data),focus)
    with pytest.raises(ValueError,match='source quantity'):
        compile_mixed(*mixed)


def test_no_implicit_conversion_and_no_double_counted_evidence(mixed):
    _,_,focus=mixed
    with pytest.raises(ValueError):
        Disclosure(topic='Revenue',series=[],references=[])
    with pytest.raises(ValueError):
        QualitativeDisclosure(kind='qualitative',topic='Revenue',series=[7],source_pages=[1])
    d=focus.model_dump()
    d['disclosures'][1]['source_pages']=[1]
    with pytest.raises(ValueError,match='outside'):
        DecisionAgenda.model_validate(d)


def test_text_only_pages_preserve_original_boundaries(mixed):
    data,_,focus=mixed
    page=data.document.pages[1]
    page.text_blocks=[]
    page.text='First passage.\n\nSecond passage.\n\n第三段原文。'
    book=passage_directory(data,focus)
    assert [row['quote'] for row in book.values()]==['First passage.','Second passage.','第三段原文。']


def legacy(focus):
    raw=focus.model_dump()
    raw['disclosures'][1]=dict(topic='Licensing',series=[],references=[])
    return raw


def test_explicit_historical_migration_does_not_rewrite_source(mixed):
    data,draft,focus=mixed
    raw=legacy(focus)
    original=deepcopy(raw)
    restored=migrate_agenda(raw,[2])
    assert restored==focus and raw==original
    rows=catalogue(data)
    checkpoint=agenda_checkpoint(data,rows,restored,'archive')
    assert restore_agenda(data,rows,json.loads(json.dumps(checkpoint)))==restored
    inputs=writer_inputs(data,rows,focus)
    assert inputs['required_evidence'][1]==dict(disclosure=2,eligible_passages=['p2b12'])
    assert inputs['required_evidence'][0]['tokens'][0][0]=='[[o0-1]]'
    assert inputs['source_paragraphs']['p2b12']['page']==2
    checkpoint['basis']['agenda']['topics'][0]['rationale']='changed'
    with pytest.raises(ValueError,match='Changed'):
        restore_agenda(data,rows,checkpoint)


@pytest.mark.parametrize('case',['quantitative','ambiguous','unknown','repeated','changed_number','no_owner'])
def test_migration_rejects_ambiguous_or_numeric_history(mixed,case):
    raw=legacy(mixed[2])
    selected=[2]
    if case=='quantitative':
        raw['priorities'][1]['quote_values']=True
    if case=='unknown':
        selected=[3]
    if case=='ambiguous':
        raw['priorities'].append(raw['priorities'][1])
    if case=='repeated':
        selected*=2
    if case=='changed_number':
        selected=[1]
    if case=='no_owner':
        raw['topics'][-1]['disclosures']=[]
    with pytest.raises(ValueError):
        migrate_agenda(raw,selected)


@pytest.mark.parametrize('case',['witness','page','block','transplant'])
def test_rebuild_checks_original_text_even_after_rehash(mixed,case):
    data,draft,focus=mixed
    saved=compile_mixed(*mixed)
    p=data.document.pages[1]
    if case=='witness':
        saved['record']['qualitative_bindings']['1.2'][0]['quote']='Invented'
    if case=='page':
        p.text='Replacement'
    if case=='block':
        p.text_blocks[0]['block_number']=8
    if case=='transplant':
        data.document.sha256='other document'
    saved['checksum']=digest(saved['record'])
    with pytest.raises(ValueError):
        restore(data,saved)
