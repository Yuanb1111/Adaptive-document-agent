"""A passage outside a graph's periods can qualify it without extending it."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.brief_chart_scope import chart_review_questions, plotted_periods
from adaptive_document_agent.agent import linked_decision_brief as linked
from adaptive_document_agent.models import ValidationIssue


def exhibits():
    line = dict(measure='Rates', unit='USD', currency='USD', scale=1, plotted=True)
    return dict(prices=dict(pdf_pages=[1], title='Rates', interpretation='Compare like products.', rows=[
        dict(line, period='FY2021'), dict(line, period='FY2023'), dict(line, period='FY2023'),
        dict(line, period='6M2024', plotted=False), dict(line, period='FY2022', unit='USD per unit'),
        dict(line, period=None)]), stores=dict(title='Stores', pdf_pages=[2], rows=[]))


def test_chart_index_preserves_gaps_and_distinct_units_and_never_promotes_support():
    data = exhibits()
    original = deepcopy(data)
    assert plotted_periods(data) == {'prices': [
        dict(measure='Rates', unit='USD', currency='USD', scale=1, periods=['FY2021', 'FY2023']),
        dict(measure='Rates', unit='USD per unit', currency='USD', scale=1, periods=['FY2022'])]}
    assert data == original


@pytest.mark.parametrize('change', [None, 'text', 'period', 'missing', 'incomplete', 'unknown', 'other',
                                   'added_note', 'changed_note'])
def test_chart_question_follows_unchanged_exhibits_even_after_unlinking(monkeypatch, change):
    charts = exhibits()
    charts['stores']['qualifications'] = ['Existing scope.']
    issues = 'Does this footnote refer to the adjacent category?'
    item = dict(analysis_slide_ids=['stores', 'prices'])
    record = dict(context_key='old', pending=[], unavailable={}, checked={'0': [issues]},
        source_context=dict(chart_brief_contract=2, linked_exhibits=deepcopy(charts)),
        candidate=dict(items=[item]))
    if change == 'text':
        charts['prices']['interpretation'] = 'Separately reported price components.'
    elif change == 'period':
        charts['prices']['rows'][0]['period'] = 'FY2024'
    elif change == 'missing':
        del charts['stores']
    elif change == 'incomplete':
        record['pending'] = [0]
    elif change == 'unknown':
        record['source_context']['chart_brief_contract'] = 1
    elif change == 'other':
        record['checked'] = {'1': [issues]}
    elif change == 'added_note':
        charts['stores']['qualifications'].append('Separate statement.')
    elif change == 'changed_note':
        charts['stores']['qualifications'][0] = 'Changed.'
    def saved(value):
        return ValidationIssue(code='executive_brief_review_checkpoint', stage='report',
                               severity='info', message=json.dumps(value))
    result = SimpleNamespace(validation_warnings=[saved(record), saved(dict(record, context_key='other'))],
        executive_brief=SimpleNamespace(items=[SimpleNamespace(analysis_slide_ids=['stores'])]))
    monkeypatch.setattr(linked, 'exhibit_directory', lambda r: charts)
    expected = [dict(slide_ids=['stores', 'prices'], question=issues)]
    assert chart_review_questions(result) == (expected if change in (None, 'added_note') else [])


def test_writer_revision_and_review_see_only_the_actual_plotted_periods(monkeypatch):
    charts = exhibits()
    points = [dict(heading='Use comparable periods', judgment='Annual rates require close monitoring.',
                  exhibit_ids=['prices', 'stores'], source_block_ids=['p1_b1','p2_b1']),
              dict(heading='Monitor openings', judgment='Reassess the rollout after openings.',
                  exhibit_ids=['stores'], source_block_ids=['p2_b1'])]
    blocks = {'p1_b1':dict(page=1, text='Annual rates climbed. Interim rates fell.'),
              'p2_b1':dict(page=2, text='Stores include new openings.')}
    calls = []
    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            data = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            assert data['plotted_periods'] == plotted_periods(charts)
            assert data['exhibits']['prices']['rows'][3]['plotted'] is False
            calls.append(schema.__name__)
            if schema is linked.DecisionDraft:
                return schema(title='Report', points=points)
            if schema.__name__ == 'DecisionRevisions':
                return schema(point_0={**points[0], 'exhibit_ids':['prices'],
                    'judgment':'Annual increases reversed in the separate interim disclosure.'})
            first = len(calls) == 2
            assert data['reader_links'][0]['chart_links'] == (['prices', 'stores'] if first else ['prices'])
            assert data['reader_links'][0]['evidence_link_blocks_and_pdf_pages'] == {'p1_b1':1, 'p2_b1':2}
            return schema(verdicts=[dict(point=0, issue='Check the chart periods.' if first else ''),
                                    dict(point=1, issue='')])
    monkeypatch.setattr(linked, 'instruction_messages', lambda _: [])
    monkeypatch.setattr(linked, 'validate_executive_brief', lambda *a, **kw: [])
    monkeypatch.setattr(linked, 'context_key', lambda *a: 'test')
    monkeypatch.setattr(linked, 'save_checks', lambda *a: None)
    data = dict(user_focus='', output_limits=dict(maximum_findings=2), evidence_blocks=blocks)
    result = SimpleNamespace(validation_warnings=[], profile=None)
    brief = linked.linked_decision_brief(Gateway(), result, data, {}, [], charts)
    assert calls == ['DecisionDraft', 'DecisionReview', 'DecisionRevisions', 'DecisionReview']
    assert brief.items[0].analysis_slide_ids == ['prices'] and len(brief.items[0].evidence) == 2
