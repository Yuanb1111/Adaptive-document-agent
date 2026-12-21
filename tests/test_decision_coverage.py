"""Preflight must open new evidence and survive a real pagination boundary."""
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.decision_checkpoint import rejection_feedback
from adaptive_document_agent.models.decision import DecisionFocus
from adaptive_document_agent.services.decision_coverage import coverage_locations, page_directory
from adaptive_document_agent.services.decision_evidence import catalogue, quantity_sources
from adaptive_document_agent.services.decision_layout import paginate_narratives
from tests.test_decision_edition import dense_page, evidence, proposal


def focus(*requests):
    return DecisionFocus(relevant=True, open_questions=['Which outcomes are still uncertain?'],
                         priorities=[dict(question='Material exposure', pages=pages, quote_values=quote)
                                     for pages, quote in requests])


def test_search_across_whole_physical_page_without_dropping_other_topics():
    result = page_directory({41:'Summary ' + 'other '*200 + 'Cash burn and CASH BURN',
                             2:'Unrelated topic', 86:'摘要' + '其他'*120 + '留存率'})
    assert result['occurrences_by_page']['cash burn'] == [(41,2)]
    assert result['occurrences_by_page']['留存率'] == [(86,1)]
    assert [n for n,_ in result['physical_page_openings']] == [2,41,86]


def test_a_material_preflight_is_bounded_and_not_empty():
    with pytest.raises(ValueError):
        focus()
    with pytest.raises(ValueError):
        focus(([0], False))
    with pytest.raises(ValueError):
        focus(*[(list(range(n,n+5)), True) for n in (1,6,11,16)])
    assert focus(([2,3],False),([3,6],True)).pages == [2,3,6]


def test_audit_notes_and_unrelated_citations_cannot_replace_visible_evidence():
    draft = proposal()
    draft.coverage = ['Net proceeds USD25 are material, see PDF page two.']
    rows = catalogue(evidence())
    pages = {1:'Sales USD18', 2:'Proceeds USD25'}
    contract = focus(([2],True),([1],False))
    point = draft.pages[0].points[0]
    point.context_pages = [1,2]
    point.text = 'Sales USD18.'
    with pytest.raises(ValueError, match='source quantity'):
        coverage_locations(contract, draft, rows, pages)
    point.text = 'Estimated proceeds USD25.'
    assert coverage_locations(contract, draft, rows, pages) == [[1],[1,2]]
    point.context_pages = [2]
    assert coverage_locations(contract, draft, rows, pages) == [[1],[2]]
    with pytest.raises(ValueError,match='visible citation'):
        coverage_locations(focus(([3],False)), draft, rows, pages)


def test_cited_literals_keep_exact_precision_and_currency():
    pages = {2:'Range HK$18.80 to HK$20.80', 4:'HK$7,520.0 million'}
    assert quantity_sources('HK$18.80 and HK$7,520.0 million', [2,4], pages) == {2,4}
    for bad in ('HK$18.8', 'HK$7,520 million', 'US$18.80', 'HK$20.08'):
        with pytest.raises(ValueError,match='absent'):
            quantity_sources(bad, [2,4], pages)


def test_material_evidence_positions_follow_continuations():
    draft = proposal()
    draft.pages[0] = dense_page()
    last = draft.pages[0].points[-1]
    last.context_pages = [44]
    last.text += ' USD150.'
    expanded, _ = paginate_narratives(draft, 3)
    positions = coverage_locations(focus(([44],True),([1],False)), expanded,
                                   catalogue(evidence()), {1:'Other', 44:'Bank credit USD150'})
    assert positions == [[2],[3]]


def test_only_same_source_rejection_can_inform_a_new_preflight(tmp_path):
    source = NS(document=NS(sha256='a'))
    draft = tmp_path/'001-DecisionDraft.json'
    draft.write_text('{}')
    target = tmp_path/'002-DecisionReview.json'
    assert rejection_feedback(draft,source) is None
    verdict = dict(accepted=False,coverage_complete=False,language_correct=True,evidence_supported=True,
                   supported_exhibits=[1],assessment='Examine the terms of financing.')
    record = dict(operation='DecisionReview',source_sha256='a',proposal=verdict)
    target.write_text(json.dumps(record))
    assert rejection_feedback(draft,source) == verdict['assessment']
    source.document.sha256 = 'b'
    with pytest.raises(ValueError,match='does not match'):
        rejection_feedback(draft,source)
    source.document.sha256 = 'a'
    verdict.update(accepted=True,coverage_complete=True)
    target.write_text(json.dumps(record))
    assert rejection_feedback(draft,source) is None
