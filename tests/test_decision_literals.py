"""The compiler may resolve written quantities but must never guess an observation."""
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.services.decision_compiler import compile_record, restore
from adaptive_document_agent.services.decision_evidence import catalogue
from adaptive_document_agent.services.decision_literals import bind_literals
from adaptive_document_agent.services.decision_references import expand, reference_book
from adaptive_document_agent.services.decision_layout import ensure_comparison
from scripts.replay_decision_draft import DraftEdits, revise_copy, tokenize
from tests.test_decision_compiler import source, proposal


def bound(text,src,pages=None):
    book = reference_book({},src,calendar_refs=True)
    if pages is None:
        pages = list(src)
    template = bind_literals(text,pages,book,src)
    return expand(template,pages,book,strict=True)


def test_flattened_table_values_and_note_markers_do_not_become_narrative_amounts():
    from adaptive_document_agent.services.decision_literals import _spans, prose_spans
    text = ('Products(1)(3) Volume nil 1,234 931 19 N/A 32 45 – 67 '
            'Unit price 1.7 2.1 2.9 Notes: (1) Sales. (3) Ancillary components. '
            'In 2024 volume was 123 units with a (2) million adjustment and a 5% margin.')
    raw = dict(_spans(3, text))
    allowed = dict(prose_spans(3, text))
    assert [s['raw'] for s in allowed.values()] == ['2024', '123', '(2) million', '5%']
    assert all(raw[k] == span and text[span['start']:span['end']] == span['raw']
               for k, span in allowed.items())
    book = reference_book({}, {3:text})
    for key, span in raw.items():
        if key not in allowed:
            with pytest.raises(ValueError, match='Unknown or uncited'):
                expand(f'[[{key}]]', [3], book, strict=True)


def test_adjacent_token_resolves_cross_page_duplicates_only():
    src={5:'10.0% or HK$13.6 million.',7:'Amount HK$13.6 million.'}
    display,plain,proof=bound('Target [[p5q0]] or HK$13.6 million.',src)
    assert display=='Target 10.0% or HK$13.6 million.'
    assert all(c['page']==5 for c in proof)
    assert '13' not in plain
    for text in ('HK$13.6 million','[[p5q0]]. Separate HK$13.6 million',
                 '[[p5q0]] or [[p7q7]] or HK$13.6 million'):
        with pytest.raises(ValueError,match='ambiguous'):
            bound(text,src)
    src[5]+=' Other use HK$13.6 million.'
    with pytest.raises(ValueError,match='ambiguous'):
        bound('[[p5q0]] or HK$13.6 million',src)
    src[5]='10.0% revenue. An unrelated amount HK$13.6 million.'
    with pytest.raises(ValueError,match='ambiguous'):
        bound('[[p5q0]] or HK$13.6 million',src)


@pytest.mark.parametrize('literal', ['HK$12.0 million','30.0%','-US$23.1 billion','2024-02-29',
    '2023年8月31日','December 31, 2024','31 December 2024','FY2023','in 2023','100 days','5.3x'])
def test_exact_typed_proof(literal):
    src={3:'Evidence '+literal+'.'}
    display,_,proof=bound(literal,src)
    assert display==literal and len(proof)==1
    c=proof[0]
    assert c['raw']==src[c['page']][c['start']:c['end']]


@pytest.mark.parametrize('wrong', ['HK$2.1','US$2.1 million','HK$2.10 million','HK$2.1 billion',
    '-HK$2.1 million','- HK$2.1 million','20%','-20.0%','20.0% million','20.0','2.1','3',
    'FY2025','FY2024','in 2026','February 30, 2026','March 2026','February 27, 2026',
    '[[p4q99]]','[[2024]','[[p4q0]] billion','RMB[[p4q0]]'])
def test_no_rounding_no_inferred_units_or_dates(wrong):
    with pytest.raises(ValueError):
        bound(wrong,{4:'HK$2.1 million, 20.0%, February 28, 2026. As of December 31, 2024.'})


@pytest.mark.parametrize('src', ['- HK$2.1 million','(HK$2.1 million)','+HK$2.1 million',
                                 'HK$2.1 million and HK$2.1 million'])
def test_no_dropped_source_sign_or_repeated_source(src):
    with pytest.raises(ValueError):
        bound('HK$2.1 million',{2:src})


def test_no_uncited_page_or_cross_date_stitching():
    with pytest.raises(ValueError):
        bound('HK$18.2 million',{4:'HK$18.2 million',7:'HK$18.2 billion'},[7])
    with pytest.raises(ValueError):
        bound('February 2024',{4:'February 2023',7:'January 2024'})
    with pytest.raises(ValueError):
        bound('February 2024',{4:'February 1, 2024 and February 29, 2024'})
    assert bound('As of February 2024',{4:'February 29, 2024'})[0]=='As of February 29, 2024'


@pytest.mark.parametrize('caption',['Year ended December 31,','Year ended 31 December'])
def test_annual_table_header_is_distinct_from_prose_years(caption):
    src={3:'In 2023 and 2024. '+caption+' 2023 2024 Revenue HK$31 million',
         4:'Year ended 31 December 2023 2024'}
    key=next(k for k,c in reference_book({},src).items() if c['display']=='HK$31 million')
    text='FY2023, FY2024 revenue [['+key+']]'
    display,_,proof=bound(text,src)
    assert display=='FY2023, FY2024 revenue HK$31 million'
    assert all(c['page']==3 for c in proof)
    assert proof[0]['annual_heading']==caption+' 2023 2024'
    with pytest.raises(ValueError,match='ambiguous'):
        bound('FY2023',src)


def test_restore_recreates_literals_against_unchanged_physical_source(monkeypatch):
    monkeypatch.setattr('adaptive_document_agent.services.compact_evidence.archive',lambda result: [])
    monkeypatch.setattr('adaptive_document_agent.services.presentation_language.resolve_language',
                        lambda profile:NS(language='en'))
    result,draft=source(),proposal()
    result.document.pages[0].text='Year ended 31 December 2024. At February 28, 2025, cash was HK$4.7 million.'
    point=draft.pages[0].points[0]
    point.context_pages=[1]
    point.text='FY2024. At February 2025, cash was HK$4.7 million.'
    saved=compile_record(result,draft,catalogue(result),[1])
    actual,_,record=restore(result,json.loads(json.dumps(saved)))
    assert actual.pages[0].points[0].text=='FY2024. At February 28, 2025, cash was HK$4.7 million.'
    assert len(record['numeric_bindings']['1.1']['cells'])==3
    assert 'February 2025' in point.text
    result.document.pages[0].text=result.document.pages[0].text.replace('Year ended','Balance at')
    with pytest.raises(ValueError):
        restore(result,saved)


@pytest.mark.parametrize('variant',['unchanged','new_page','new_unit','bad_window','line'])
def test_layout_fallback_is_limited_to_comparable_bars(variant):
    draft=proposal()
    exhibit=draft.exhibits[0]
    original=exhibit.model_dump()
    exhibit.layout='table'
    rows={m.series:NS(unit='RMB',periods=('FY2021','FY2022')) for m in exhibit.measures}
    last=exhibit.measures[-1]
    if variant=='new_unit':
        rows[last.series].unit='days'
    if variant=='bad_window':
        rows[last.series].periods=('FY2022','FY2023')
    if variant=='line':
        last.mark='line'
    if variant=='new_page':
        draft.pages.append(exhibit.model_copy(deep=True,update={'layout':'charts'}))
    before=exhibit.model_dump()
    ensure_comparison(draft,rows)
    assert exhibit.model_dump()==(original if variant=='unchanged' else before)


def test_archive_binding_precedes_edits():
    result,draft=source(),proposal()
    original=draft.pages[0].points[0]
    original.context_pages=[1]
    original.text='Price USD15.'
    bound,added=tokenize(result,draft,catalogue(result))
    assert added=={'1.1':['p1q7']} and original.text=='Price USD15.'
    changes=DraftEdits(draft_sha256='doc',agenda_checksum='preflight',reason='Clarify price',
                       points={'1.1':dict(text='Price is [[p1q7]].',add_pages=[2])})
    revised=revise_copy(bound,changes,'doc','preflight',{1,2})
    assert revised.pages[0].points[0].context_pages==[1,2] and original.context_pages==[1]
    with pytest.raises(ValueError,match='unread'):
        revise_copy(bound,changes,'doc','preflight',{1})
    with pytest.raises(ValueError,match='different'):
        revise_copy(bound,changes,'doc','changed',{1,2})
    changes.points['1.1'].text='New price [[p1q9]].'
    with pytest.raises(ValueError,match='removes'):
        revise_copy(bound,changes,'doc','preflight',{1,2})
    original.text='Price USD42.'
    with pytest.raises(ValueError,match='unverified'):
        tokenize(result,draft,catalogue(result))
