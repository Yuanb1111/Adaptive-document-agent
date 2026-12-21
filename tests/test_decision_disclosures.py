"""Financial evidence has to survive revisions, reflow, review and reload."""
import json

import pytest

from adaptive_document_agent.agent.decision_disclosures import CoveragePatch, revise_disclosures
from adaptive_document_agent.models.decision import DecisionReview, DisclosureFocus, read_focus
from adaptive_document_agent.services.decision_compiler import compile_record, restore, approved_record, source_pages
from adaptive_document_agent.services.decision_coverage import evidence_directory
from adaptive_document_agent.services.decision_evidence import catalogue, checked_edition, digest
from tests.test_decision_compiler import source
from tests.test_decision_edition import proposal


@pytest.fixture
def example(monkeypatch):
    monkeypatch.setattr('adaptive_document_agent.services.compact_evidence.archive',lambda result: [])
    from types import SimpleNamespace
    monkeypatch.setattr('adaptive_document_agent.services.presentation_language.resolve_language',
                        lambda profile:SimpleNamespace(language='English'))
    data, draft = source(), proposal()
    data.document.pages[0].text='Bank facilities US$15 expire from May 2025 to March 2026.'
    point = draft.pages[0].points[0]
    point.text='Undrawn credit was [[p1q16]].'
    point.context_pages=[1]
    focus = DisclosureFocus(relevant=True,priorities=[dict(question='Available funding',pages=[1],quote_values=True)],
                           open_questions=[],disclosures=[dict(topic='Unused line',series=[],references=['p1q16'])])
    return data, draft, focus


def test_directory_separates_quantities_on_one_page(example):
    data,_,_ = example
    directory = evidence_directory(source_pages(data),catalogue(data))
    assert directory['excerpts'][0][2]=={'p1q16':'US$15','p1q38':'2025','p1q52':'2026'}
    assert {x[0] for x in directory['series']}==set(catalogue(data))


def test_shared_page_or_notes_are_insufficient(example):
    data,draft,focus = example
    focus.disclosures[0].references += ['p1q38','p1q52']
    draft.coverage=['The expiry is between May 2025 and March 2026.']
    draft.pages[0].points[1].context_pages=[1]
    with pytest.raises(ValueError,match='Missing visible evidence'):
        compile_record(data,draft,catalogue(data),[1],focus=focus)


def test_other_series_on_identical_source_is_not_coverage(example):
    data,draft,focus = example
    focus.disclosures[0].series=[5]
    with pytest.raises(ValueError,match='Missing visible evidence'):
        compile_record(data,draft,catalogue(data),[1],focus=focus)


def test_unplanned_number_does_not_cover_a_quantitative_priority(example):
    data,draft,focus = example
    focus.disclosures[0].series=[1]
    focus.disclosures[0].references=[]
    with pytest.raises(ValueError,match='source quantity'):
        compile_record(data,draft,catalogue(data),[1],focus=focus)


@pytest.mark.parametrize('change',['duplicate','missing','unknown','repeat'])
def test_no_empty_or_duplicate_commitments(example,change):
    _,_,focus = example
    raw = focus.model_dump()
    if change=='duplicate':
        raw['disclosures']*=2
    elif change=='missing':
        raw['disclosures']=[]
    elif change=='unknown':
        raw['disclosures'][0]['references']=[]
    else:
        raw['disclosures'][0]['references']*=2
    with pytest.raises(ValueError):
        read_focus(raw)


def revision(example):
    data,draft,focus = example
    parent = compile_record(data,draft,catalogue(data),[1],focus=focus)
    rejection = DecisionReview(accepted=False,language_correct=True,evidence_supported=True,
        coverage_complete=False,supported_exhibits=[1],assessment='The drawdown windows are absent.')
    patch = CoveragePatch(parent=parent['checksum'], verdict=digest(rejection.model_dump()),
        disclosures=[dict(topic='Draw windows',series=[1],references=['p1q38','p1q52'])],exhibits=[],
        points=[dict(page=1,point=2,replacement=dict(heading='Availability',
             text='The lines expire from May [[p1q38]] to March [[p1q52]].',context_pages=[1]))])
    return data,parent,rejection,patch


def test_actual_prior_rejection_is_not_inherited_or_overwritten(example):
    data,parent,rejection,patch = revision(example)
    original = json.dumps(parent)
    with pytest.raises(ValueError,match='rejected'):
        approved_record(data,parent,rejection)
    revised = revise_disclosures(data,parent,rejection,patch)
    draft,_,record = restore(data,json.loads(json.dumps(revised)))
    assert record['review'] is None and json.dumps(parent)==original
    assert draft.pages[0].points[1].text=='The lines expire from May 2025 to March 2026.'
    assert record['disclosure_locations'][1]==dict(topic='Draw windows',exhibits={'1':[2]},
                                                    points={'p1q38':['1.2'],'p1q52':['1.2']})
    data.decision_edition=record
    with pytest.raises(ValueError,match='unreviewed'):
        checked_edition(data)
    revised['record']['disclosure_locations'].clear()
    revised['checksum']=digest(revised['record'])
    with pytest.raises(ValueError,match='required disclosure'):
        restore(data,revised)


@pytest.mark.parametrize('change',['stale','altered','unrelated','drop','literal','repeat','partial','displace'])
def test_prevent_unverified_repairs(example,change):
    data,parent,rejection,patch = revision(example)
    if change=='stale':
        patch.parent='old'
    if change=='altered':
        rejection.assessment='Another decision.'
    if change=='unrelated':
        rejection.evidence_supported=False
        patch.verdict=digest(rejection.model_dump())
    if change=='drop':
        from adaptive_document_agent.agent.decision_disclosures import ExhibitChange
        exhibit=proposal().exhibits[0]
        exhibit.measures[0].series=5
        patch.exhibits.append(ExhibitChange(page=2,replacement=exhibit))
    if change=='literal':
        patch.points[0].replacement.text+=' Guaranteed until 2030.'
    if change=='repeat':
        patch.points*=2
    if change=='partial':
        patch.points[0].replacement.text='Expires from May [[p1q38]].'
    if change=='displace':
        patch.points[0].point=1
    with pytest.raises(ValueError):
        revise_disclosures(data,parent,rejection,patch)
