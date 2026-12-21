"""Safety boundaries of the decision compiler. No gateways or external files needed."""
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.models.decision import DecisionFocus, DecisionReview
from adaptive_document_agent.services.decision_compiler import (
    compile_record, diagnostic_preview, restore, approved_record, source_pages,
)
from adaptive_document_agent.services.decision_evidence import catalogue, checked_edition, digest, quoted_figures
from adaptive_document_agent.services.decision_layout import columns, point_offsets
from adaptive_document_agent.services.decision_references import (
    expand, reference_book, writer_references, materialize,
)
from tests.test_decision_edition import evidence, proposal
from tests.test_decision_units import table_data


def source():
    data = evidence()
    data.document.sha256 = 'doc'
    data.decision_edition = None
    table = data.document.pages[0].tables[0]
    table.default_currency, table.default_unit_scale = 'USD',1000
    table.unit_header = 'USD in thousands'
    return data


def test_reference_book_keeps_types_and_denominators():
    data = table_data()
    pages = source_pages(data)
    fields = writer_references(data, pages)
    assert len(fields['cells']) == 4
    book = reference_book(quoted_figures(data, {1}), pages)
    text, _, proof = expand('[[o0-1]] and [[o0-2]]', [1], book, strict=True)
    assert text == 'Gross profit (6M2023) US$39.1 thousand and Gross profit (6M2023) 39.1%'
    assert proof[0]['column']==1 and proof[1]['header']=='%of Revenue'


@pytest.mark.parametrize('text', ['[[wrong]]','RMB[[o0-2]]','-[[o0-2]]','[[o0-2]] million',
                                  '[[o0-2]]%', '2020 [[o0-2]]','[[o0-2]','123'])
def test_reject_overrides_and_unknown_references(text):
    data = source()
    with pytest.raises(ValueError):
        expand(text,[1],reference_book(quoted_figures(data,{1}),source_pages(data)),strict=True)


def test_page_spans_are_exact_slices():
    text = 'Consider HK$20.0 million and 10.25% in 2024.'
    book = reference_book({}, {5:text})
    assert [x['display'] for x in book.values()]==['HK$20.0 million','10.25%','2024']
    for key,cell in book.items():
        assert cell['raw']==text[cell['start']:cell['end']]
        with pytest.raises(ValueError, match='uncited'):
            expand('[['+key+']]',[3],book,strict=True)


def test_legacy_rebind_requires_matching_alias_month_and_unit():
    data, plan = source(), proposal()
    table = data.document.pages[0].tables[0]
    for j in (1,2):
        period = f'202{j}-10-31'
        table.column_periods[j] = period
        for o in data.observations:
            if o.column_id == j:
                o.period, o.as_of_date = period,period
    rows = catalogue(data)
    original = 'October Price was US$120 thousand and Costs US$120 thousand, unaudited.'
    def bind(text):
        draft = plan.model_copy(deep=True)
        p = draft.pages[0].points[0]
        p.context_pages, p.text = [1], text
        materialize(data, draft, rows, source_pages(data), legacy=True)
        return p.text
    assert bind(original)==('Operating line 0 (2022-10-31) US$120 thousand and '
                            'Operating line 1 (2022-10-31) US$120 thousand, unaudited.')
    for old,new in [('October','March'),('October','October 2021'),('thousand','million'),('US$','RMB')]:
        changed = original.replace(old,new)
        assert bind(changed)==changed


def test_columns_fit_before_copy_changes():
    section = proposal().pages[0]
    section.points = [section.points[0].model_copy(update={'text':'Margin '*31}) for _ in range(4)]
    shape = columns(section,4)
    assert shape.body_pt >= 14 and shape.body_x < 4.58
    assert all(y+h<=4.01 for y,h in point_offsets(section,4))


@pytest.fixture
def compiled(monkeypatch):
    data, plan = source(), proposal()
    # The small unit fixture has no upstream publication; those gates are integration-tested.
    monkeypatch.setattr('adaptive_document_agent.services.compact_evidence.archive',lambda result: [])
    monkeypatch.setattr('adaptive_document_agent.services.presentation_language.resolve_language',
                        lambda profile:NS(language='en'))
    p = plan.pages[0].points[0]
    p.context_pages, p.text = [1], 'Check [[o0-1]] before committing.'
    focus = DecisionFocus(relevant=True,priorities=[dict(question='Price',pages=[1],quote_values=True)],
                          open_questions=[])
    record = compile_record(data, plan, catalogue(data), [1], focus=focus)
    assert p.text.startswith('Check [[')
    assert record['record']['templates']=={'1.1':p.text}
    assert 'US$(110) thousand' in record['record']['draft']['pages'][0]['points'][0]['text']
    return data, json.loads(json.dumps(record))


def test_preview_never_confers_approval(compiled):
    data, saved = compiled
    with diagnostic_preview(data, saved):
        assert checked_edition(data)[0].subject=='Operations'
    assert data.decision_edition is None
    data.decision_edition = saved['record']
    with pytest.raises(ValueError,match='unreviewed'):
        checked_edition(data)


def test_review_required_and_separate_from_compilation(compiled):
    data, saved = compiled
    review = DecisionReview(accepted=False, language_correct=True, evidence_supported=True,
        coverage_complete=False, supported_exhibits=[1], assessment='Source coverage is incomplete.')
    with pytest.raises(ValueError,match='rejected'):
        approved_record(data, saved, review)
    assert saved['record']['review'] is None
    review.accepted = review.coverage_complete = True
    data.decision_edition = approved_record(data, saved, review)
    assert checked_edition(data)[0].subject=='Operations'
    assert saved['record']['review'] is None


@pytest.mark.parametrize('change', ['amount','source','template','proof','checksum','review'])
def test_restore_rechecks_against_original(compiled, change):
    data, saved = compiled
    record = saved['record']
    if change=='amount':
        record['draft']['pages'][0]['points'][0]['text']='Changed.'
    if change=='source':
        data.observations[0].value=17
    if change=='template':
        record['templates']['1.1']='Check [[o1-1]].'
    if change=='proof':
        record['numeric_bindings']['1.1']['cells'][0]['metric']='Other'
    if change=='review':
        record['review']={'accepted':True}
    saved['checksum'] = digest(record) if change!='checksum' else 'invalid'
    with pytest.raises(ValueError):
        restore(data,saved)


def test_local_revision_preserves_target_and_rejects_foreign_links():
    from adaptive_document_agent.agent.decision_patch import Revision, revise
    a, b = proposal(), proposal()
    b.exhibits[0].measures[0].series = 5
    edit = Revision(operation='insert', page=2, donor='b', source_page=2)
    revised = revise(a,[edit],lambda _:b)
    assert revised.pages[0].points[0].exhibit==2
    assert revised.exhibits[1]==a.exhibits[0] and a.pages[0].points[0].exhibit==1
    edit.source_page = 1
    with pytest.raises(ValueError,match='foreign'):
        revise(a,[edit],lambda _:b)


def test_review_resume_asks_for_only_the_independent_verdict(monkeypatch, compiled):
    from adaptive_document_agent.models.decision import SemanticReview
    from adaptive_document_agent.agent import decision_edition
    data, saved = compiled
    monkeypatch.setattr(decision_edition,'_context',lambda _: {})
    calls = []
    def reject(gateway,schema,task,packet):
        calls.append(schema)
        assert packet['proposal']==saved['record']['draft']
        assert packet['physical_pages']==source_pages(data)
        return DecisionReview(accepted=False, language_correct=True, evidence_supported=True,
            coverage_complete=False,supported_exhibits=[1],assessment='A material omission.')
    monkeypatch.setattr(decision_edition,'_ask',reject)
    with pytest.raises(ValueError,match='rejected'):
        decision_edition.review_proposal(None,data,saved,lambda _:None,True)
    assert calls==[SemanticReview] and data.decision_edition is None


def test_replay_stops_before_invalid_or_incomplete_history(tmp_path):
    from scripts.replay_decisions import verify_history
    folder = tmp_path/'decision-example'/'live'
    folder.mkdir(parents=True)
    (folder/'run_summary.json').write_text(json.dumps(dict(mode='live_decision_edition',status='failed',
        started_at='1',original_sha256='doc',llm_calls=1,model='test')))
    history = dict(source_sha256='doc',model='test',runs={})
    with pytest.raises(ValueError,match='inventory'):
        verify_history(tmp_path,history,source())
    (folder/'response.json').write_text('{}')
    history['runs']['decision-example']=dict(files={'response.json':'modified'})
    with pytest.raises(ValueError,match='Changed response'):
        verify_history(tmp_path,history,source())
