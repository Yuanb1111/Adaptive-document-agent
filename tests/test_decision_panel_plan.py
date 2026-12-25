"""A model owns the comparisons. Only complete, compatible plans can reach independent review."""
from types import SimpleNamespace as Row
from copy import deepcopy

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.decision_panel_plan import panel_schema, project_plan
from adaptive_document_agent.agent.decision_draft_schema import draft_schema, read_draft

ROWS = {i:Row(periods=('FY22', 'FY23') if i <= 4 else ('3M22', '3M23')) for i in range(1, 9)}
BUDGET = dict(authorable_pages=6, maximum_exhibits=3)


def choices():
    def purpose(name):
        return dict(topic=name, level='P0', rationale='Material to demand.')
    def inputs(start):
        return [dict(series=start, label='Sales', mark='bar'), dict(series=start+1,label='Costs',mark='bar')]
    return dict(relevant=True, priorities=[dict(question='Sustained margins?',pages=[5],quote_values=True)],
                open_questions=['How resilient is demand?'],
                primary=dict(charts=dict(w1=inputs(1)),purpose=purpose('Annual profitability')),
                supporting=[dict(table=dict(w2=inputs(5)),purpose=purpose('Interim profitability'))],
                prose=[dict(**purpose('Financing'), references=['p5q9'],source_pages=[5]),
                       dict(**purpose('Priority risk'), references=[],source_pages=[7])])


def test_plan_keeps_original_ids_and_citations_even_when_writer_reorders():
    schema = panel_schema(ROWS, BUDGET)
    schema.wire_schema()
    focus, panels = project_plan(schema.model_validate(choices()), ROWS)
    assert [d.series for d in focus.disclosures[:2]] == [[1,2], [5,6]]
    assert focus.disclosures[2].references == ['p5q9']
    assert focus.disclosures[3].source_pages == [7]
    assert [t.disclosures for t in focus.topics] == [[1],[2],[3],[4]]
    writer = draft_schema(6,panels=panels)
    writer.wire_schema()
    pages = [dict(panel=n, title='Test demand', takeaway='Limited evidence', implication='Inspect costs',
                  context_pages=[]) for n in [2, 1]]
    data = dict(subject='Profitability', introduction_after=1, pages=pages, coverage=['Scope'])
    draft = read_draft(writer.model_validate(data), panels=panels)
    assert [x.layout for x in draft.pages] == ['table', 'charts']
    assert [m.series for m in draft.pages[0].measures] == [5,6]
    with pytest.raises(ValueError,match='Missing preflight'):
        read_draft(writer.model_validate(dict(data,pages=pages[:1])),panels=panels)
    with pytest.raises(ValueError,match='repeated preflight'):
        read_draft(writer.model_validate(dict(data,pages=pages*2)),panels=panels)


def test_no_cross_window_measure_or_duplicate_series_or_unbudgeted_exhibit():
    schema = panel_schema(ROWS, BUDGET)
    case = choices()
    case['primary']['charts']['w1'][0]['series'] = 5
    with pytest.raises(ValidationError):
        schema.model_validate(case)
    case['primary']['charts']['w1'][0]['series'] = 2
    with pytest.raises(ValueError,match='repeats an evidence'):
        project_plan(schema.model_validate(case),ROWS)
    case = choices()
    case['supporting'] *= 3
    with pytest.raises(ValidationError):
        schema.model_validate(case)
    case = choices()
    case['primary']['charts']['w1'][0]['label'] = 'Costs'
    with pytest.raises(ValueError,match='distinct display'):
        project_plan(schema.model_validate(case),ROWS)


def test_large_catalogue_still_checks_window_locally():
    rows = {**ROWS, **{k:Row(periods=('FY22','FY23')) for k in range(9, 1200)}}
    schema = panel_schema(rows, BUDGET)
    schema.wire_schema()
    case = deepcopy(choices())
    case['primary']['charts']['w1'][0]['series'] = 8
    with pytest.raises(ValueError,match='window'):
        project_plan(schema.model_validate(case),rows)


def test_point_contract_does_not_turn_an_allocation_share_into_a_negative():
    from adaptive_document_agent.agent.decision_draft_schema import PanelPoint
    args = dict(heading='Allocation', exhibit=None, context_pages=[7], supporting_series=[], passages=[])
    assert PanelPoint(**args, text='Research represents [[p7q90]] of the proceeds.').context_pages == [7]
    assert PanelPoint(**args, text='研发占比为[[p7q90]]。').context_pages == [7]
    complete = 'Research represents [[p7q90]] of the proceeds and ' + 'other uses include '*10 + 'training.'
    assert len(complete) > 216 and PanelPoint(**args, text=complete).text == complete
    for body in ('Research ([[p7q90]]).', 'Research represents 20%.', 'x'*217,
                 'The largest distribution channel is', 'Research [[p7q90]]. Another par'):
        with pytest.raises(ValidationError):
            PanelPoint(**args, text=body)


def test_date_choice_is_explicit_when_two_sources_share_a_reporting_date():
    from adaptive_document_agent.services.decision_references import (
        date_references, reference_book, expand, bind_literals,
    )
    pages = {7:'Cash on July 31, 2021.', 8:'Debt on July 31, 2021.'}
    book = reference_book({}, pages, calendar_refs=True)
    choices = date_references(pages)
    assert choices[7] != choices[8]
    with pytest.raises(ValueError, match='ambiguous'):
        bind_literals('Debt as of July 31, 2021.', [7,8], book, pages)
    key, label = choices[8][0]
    visible, _, cells = expand(f'Debt as of [[{key}]].', [7,8], book, strict=True)
    assert visible == 'Debt as of July 31, 2021.' and cells[0]['page'] == 8
    assert label == pages[8][cells[0]['start']:cells[0]['end']]
