"""Bounded scoring must be able to see independent evidence from the selected scope."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.candidate_generator import AnalysisCandidateGenerator
from adaptive_document_agent.agent.value_scorer import AnalysisValueScorer
from adaptive_document_agent.document_model import DocumentIndex
from adaptive_document_agent.models import AnalysisCandidate, DocumentProfile, Observation, SourceEvidence


def sources(spec):
    rows, candidates = [], []
    for i,(page, name, confidence) in enumerate(spec):
        keys = []
        for j in range(3):
            keys.append(f'o{i}-{j}')
            rows.append(Observation(id=keys[-1], metric_original=name,
                raw_value=str(j+30), value=j+30, period=f'FY{2019+j}',confidence=confidence,
                evidence=[SourceEvidence(page=page, text=str(j+30),
                          extraction_method='test', confidence=confidence)]))
        for method in ['absolute_change', 'percentage_change', 'cagr', 'linear_trend']:
            candidates.append(AnalysisCandidate(id=f'{i}-{method}', title=name, metric=name,
                analysis_type=method, observation_ids=keys, reason='Comparable series.'))
    return candidates, DocumentIndex(rows), DocumentProfile(metrics=list(dict.fromkeys(c.metric for c in candidates)))


def select(args, n):
    return AnalysisCandidateGenerator._prefilter(*args,maximum=n)


def test_different_sources_survive_a_full_window_without_duplicate_transformations():
    args = sources([(41, f'Line {i}', .92) for i in range(100)] +
                   [(17, f'Capacity {i}', .65) for i in range(45)])
    candidates, index, profile = args
    originals = deepcopy(candidates)
    window = select(args, 160)
    assert len(window) == len({c.id for c in window}) == 160
    assert len({c.metric for c in window}) == 145
    assert {c.analysis_type for c in window[:145]} == {'absolute_change'}
    assert all(any(c is original for original in candidates) for c in window)
    assert select((candidates[::-1],index,profile),160) == window
    assert originals == candidates


def test_source_rotation_when_distinct_measures_exceed_capacity():
    args = sources([(2, f'Line {i}', .93) for i in range(10)] +
                   [(37, 'Asset life', .76), (18, 'Downtime', .6)])
    window = select(args, 3)
    assert {args[1].get(c.observation_ids[0]).source_page for c in window} == {2,18,37}


def test_other_input_sets_precede_duplicate_tools_but_do_not_erase_any_observation():
    args = sources([(1, 'Orders', .9), (3, 'Orders', .72), (4, 'Returns', .61)])
    selected = select(args, 3)
    assert {c.metric for c in selected[:2]} == {'Orders', 'Returns'}
    assert len({tuple(c.observation_ids) for c in selected}) == 3
    assert len(select(args, 200)) == len(args[0])
    assert select(args, 0) == []


@pytest.mark.parametrize('defect', ['absent', 'valueless', 'uncertain'])
def test_weak_input_cannot_displace_supported_comparisons(defect):
    args = sources([(2,'West', .8),(3,'East', .72),(9,'Unverified', .9)])
    if defect == 'absent':
        for c in args[0][-4:]:
            c.observation_ids = ['missing', 'o2-1', 'o2-2']
    else:
        for i in range(3):
            o = args[1].get(f'o2-{i}')
            if defect == 'valueless':
                o.value = None
            else:
                o.confidence = .1
    assert all(c.metric != 'Unverified' for c in select(args, 4))


def test_scoring_window_has_no_say_in_semantic_verdicts_or_audit():
    args = sources([(10, f'Unit {i}', .9) for i in range(48)] + [(7, 'Other group', .65)])
    class Reject:
        def generate_structured(self, messages, schema, **kwargs):
            return schema(scores=[])
    scores = AnalysisValueScorer(Reject()).score(*args)
    assert len(scores) == len(args[0])
    assert all(s.rejected for s in scores)
    assert sum('outside candidate review budget' in s.reasons for s in scores) == len(scores)-160
    assert sum('model omitted candidate decision' in s.reasons for s in scores) == 160


def test_compact_scoring_context_keeps_only_represented_source_headings():
    from adaptive_document_agent.agent.value_scorer import _ranking_packet, _scoring_transport
    from adaptive_document_agent.models.coverage import SectionCoverage, SourceCoverage
    candidates, index, profile = sources([(4,'Orders',.8)])
    profile.metrics = ['Large discovery inventory'] * 1000
    profile.source_coverage = SourceCoverage(sections=[
        SectionCoverage(id='a',title='Delivery statistics',start_page=1,end_page=7),
        SectionCoverage(id='b',title='Components',start_page=3,end_page=5,level=2),
        SectionCoverage(id='c',title='Supplier terms',start_page=8,end_page=9),
        SectionCoverage(id='d',title='Page range',start_page=1,end_page=8,origin='page_window')])
    original = deepcopy(profile)
    evidence = {o.id:[o.period, o.raw_value, None, None, None, {}, [o.metric_original], [4]]
                for o in index.observations}
    data = _ranking_packet(_scoring_transport(candidates, profile), evidence)
    context = data['document_profile']['source_coverage']
    assert context['represented_sections'] == [
        dict(title='Delivery statistics',start_page=1,end_page=7),
        dict(title='Components',start_page=3,end_page=5)]
    assert not context['full_source_review_complete'] and profile == original
