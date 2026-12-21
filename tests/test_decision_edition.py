"""Regression tests for complete-file budgeting and paired source windows."""
from types import SimpleNamespace as NS

import pytest
from pptx import Presentation

from adaptive_document_agent.models.decision import DecisionReview, DecisionDraft
from adaptive_document_agent.services.decision_evidence import (
    source_amount, check_plan, require_review, catalogue,
)
from adaptive_document_agent.services.decision_render import _charts, _table
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH, _base_slide
from adaptive_document_agent.services.presentation_requirements import apply_presentation_budget, fixed_presentation_budget
from adaptive_document_agent.services.slide_budgets import require_exported_budgets
from tests.test_body_data_index_v134 import deck_with_index, roundtrip


def test_complete_file_limit_counts_index_and_closing():
    result, deck = deck_with_index(body=18, index=3)
    result.profile.report_requirements = apply_presentation_budget(None, '', fixed_presentation_budget())
    with pytest.raises(ValueError, match='report all has 21'):
        require_exported_budgets(roundtrip(deck), result)
    result, deck = deck_with_index(body=17, index=3)
    result.profile.report_requirements = apply_presentation_budget(None, '', fixed_presentation_budget())
    require_exported_budgets(roundtrip(deck), result)


@pytest.mark.parametrize('raw,amount', [('(1,500)', -1500), ('12.5%', 12.5), ('—', None), ('NaN', None)])
def test_signed_inputs(raw,amount):
    assert source_amount(raw) == amount


def evidence():
    from adaptive_document_agent.models import Observation, SourceEvidence
    rows, observations = [], []
    periods = [None, 'FY2022','FY2023','6M2022','6M2023']
    headers = ['Name','A','B','C','D']
    for i in range(3):
        name = f'Operating line {i}'
        row = NS(cells=[name,'(110)','120','80','90'],page=1,alignment_status='resolved')
        rows.append(row)
        for j,value in enumerate([-110,120,80,90],1):
            raw = row.cells[j]
            proof = SourceEvidence(page=1, text=raw, table_id='t', row_label=name, column_label=headers[j],
                                   extraction_method='digital_table',confidence=1)
            observations.append(Observation(id=f'o{i}-{j}', metric_original=name, metric_canonical=name,
                value=value*1000, raw_value=raw, unit='currency', currency='USD', raw_unit='USD thousands',
                unit_scale=1000, table_id='t', row_id=i, column_id=j, period=periods[j],
                period_type='fiscal_year' if j<3 else 'interim_flow', validation_status='valid',
                evidence=[proof], confidence=1))
    table=NS(table_id='t', rows=rows, column_periods=periods, headers=headers)
    return NS(observations=observations,document=NS(pages=[NS(page_number=1,text='Source USD15', tables=[table])]),
              presentation_plan=NS(company=NS(summary_pages=[])),profile=NS(report_requirements=None))


def proposal():
    point = dict(heading='Costs',text='Test the cost base.',exhibit=1,context_pages=[])
    page = dict(layout='narrative', title='Operating outlook',takeaway='Check margins',points=[point]*3)
    pair = dict(layout='charts', title='Operating measures',takeaway='Together',implication='Check price and costs.',
                context_pages=[],measures=[dict(series=1,label='Price'),dict(series=3,label='Costs')])
    return DecisionDraft(subject='Operations',introduction_after=1,
                         pages=[page,pair], coverage=['Cost trends'])


def test_only_exact_cells_qualify_and_interims_do_not_join_full_years():
    result = evidence()
    rows = catalogue(result)
    assert len(rows)==6 and rows[1].periods==('FY2022','FY2023') and rows[2].periods==('6M2022','6M2023')
    assert rows[1].change=='+230'
    result.observations[0].value = 110000
    assert len(catalogue(result))==5
    result.document.pages[0].tables[0].rows[1].cells[2] = '42'
    assert len(catalogue(result))==4


@pytest.mark.parametrize('issue',['period','duplicate','id','literal','page','link','number'])
def test_bad_publication_input_is_rejected(issue):
    result = evidence()
    rows = catalogue(result)
    draft = proposal()
    check_plan(result,draft,rows,[1])
    point = draft.narratives[0].points[0]
    if issue in ('period','duplicate','id'):
        draft.exhibits[0].measures[1].series = {'period':2,'duplicate':1,'id':90}[issue]
    if issue=='literal':
        point.text='The price is USD50.'
        point.context_pages=[1]
    if issue=='page':
        point.context_pages=[99]
    if issue=='link':
        point.exhibit=3
    if issue=='number':
        draft.exhibits[0].takeaway='Improvement of 3%'
    with pytest.raises(ValueError):
        check_plan(result,draft,rows,[1])


def test_independent_review_requires_complete_coverage():
    review = DecisionReview(accepted=True, language_correct=True,evidence_supported=True,
                            coverage_complete=True,supported_exhibits=[],assessment='Must verify each exhibit.')
    with pytest.raises(ValueError):
        require_review(proposal(),review)
    review.supported_exhibits=[1]
    require_review(proposal(),review)
    review.coverage_complete=False
    with pytest.raises(ValueError):
        require_review(proposal(),review)


def test_native_pair_and_table_roundtrip():
    from adaptive_document_agent.models.decision import Measure
    from adaptive_document_agent.services.slide_compositor import validate_composed_geometry
    deck = Presentation(BUNDLED_TEMPLATE_PATH)
    rows = catalogue(evidence())
    ex = proposal().exhibits[0]
    slide = _base_slide(deck,ex.title,ex.takeaway)
    slide.name='composed_sample'
    _charts(slide,ex,rows,1.55,5.3)
    ex.measures.append(Measure(series=5,label='Earnings'))
    ex.layout = 'table'
    _table(_base_slide(deck,'Earnings','Operating result'),ex,rows,1.55,5.3,False)
    validate_composed_geometry(deck)
    saved=roundtrip(deck)
    charts=[s.chart for s in saved.slides[-2].shapes if s.has_chart]
    assert len(charts)==2
    for c in charts:
        assert tuple(c.series[0].values)==(-110,120)
        assert tuple(t.label for t in c.plots[0].categories)==('FY2022','FY2023')
    assert next(s.table for s in saved.slides[-1].shapes if s.has_table).cell(1,2).text=='(110)'

def test_independent_page_order_and_binding():
    result = evidence()
    rows = catalogue(result)
    plan = proposal()
    plan.pages.reverse()
    point = plan.narratives[0].points[0]
    point.exhibit = None
    point.context_pages = [1]
    point.text = 'Source USD15'
    for n in range(1,5):
        plan.narratives[0].points = [point]*n
        for position in range(3):
            plan.introduction_after = position
            check_plan(result, DecisionDraft.model_validate(plan.model_dump()), rows, [1])
    plan.introduction_after = 3
    with pytest.raises(ValueError,match='position'):
        check_plan(result, plan, rows, [1])
    plan.introduction_after = 0
    result.presentation_plan.company.summary_pages = list(range(5))
    plan.pages += [plan.narratives[0]]*11
    check_plan(result, plan, rows, [1])
    plan.pages.append(plan.narratives[0])
    with pytest.raises(ValueError,match='physical budget'):
        check_plan(result, plan, rows, [1])


@pytest.mark.parametrize('layout,count', [('charts',3),('chart_table',1)])
def test_native_layout_choice_with_identical_measures(layout,count):
    from adaptive_document_agent.models.decision import Measure
    from adaptive_document_agent.services.slide_compositor import validate_composed_geometry
    from pptx.enum.chart import XL_CHART_TYPE
    deck = Presentation(BUNDLED_TEMPLATE_PATH)
    rows = catalogue(evidence())
    ex = proposal().exhibits[0]
    ex.measures.append(Measure(series=5,label='Earnings'))
    ex.measures[0].mark = 'line'
    ex.layout = layout
    slide = _base_slide(deck,ex.title,ex.takeaway)
    slide.name = 'composed_sample'
    _charts(slide,ex,rows,1.55,5.3)
    if layout == 'chart_table':
        _table(slide,ex,rows,1.55,5.3,False)
    validate_composed_geometry(deck)
    slide = roundtrip(deck).slides[-1]
    charts = [s.chart for s in slide.shapes if s.has_chart]
    assert len(charts)==count
    assert charts[0].chart_type in (XL_CHART_TYPE.LINE, XL_CHART_TYPE.LINE_MARKERS)
    assert all(tuple(c.series[0].values)==(-110,120) for c in charts)
    if layout == 'chart_table':
        table = next(s.table for s in slide.shapes if s.has_table)
        assert table.cell(1,0).text=='FY2022' and table.cell(1,1).text=='(110)'


def test_long_takeaway_that_fits_is_preserved():
    from adaptive_document_agent.services.decision_layout import editorial_fields
    draft = proposal()
    text = ('Fresh evidence on margins and operating cash flow would change the investment view '
            'if both improvements are sustained.')
    assert len(text)==118
    draft.pages[0].takeaway = text
    assert list(editorial_fields(draft))==[]
    deck = Presentation(BUNDLED_TEMPLATE_PATH)
    _base_slide(deck, draft.pages[0].title, text, measured_copy=True)
    assert text in [s.text for s in roundtrip(deck).slides[-1].shapes if s.has_text_frame]


def test_fitting_restricts_edits_to_actual_overflow_and_keeps_amounts():
    from adaptive_document_agent.models.decision import FittedCopy
    from adaptive_document_agent.services.decision_layout import editorial_fields, apply_copy_edits
    draft = proposal()
    point = draft.narratives[0].points[0]
    point.text = 'USD15 ' + 'cost base '*120
    key, = [field for field, *_ in editorial_fields(draft)]
    assert key=='pages.0.points.0.text'
    with pytest.raises(ValueError,match='exactly'):
        apply_copy_edits(draft, FittedCopy(edits=[dict(field='subject',text='Rewrite all')]))
    with pytest.raises(ValueError,match='numerical'):
        apply_copy_edits(draft, FittedCopy(edits=[dict(field=key,text='Cost USD55')]))
    apply_copy_edits(draft, FittedCopy(edits=[dict(field=key,text='Cost USD15')]))
    assert point.text=='Cost USD15' and not list(editorial_fields(draft))


def test_import_previous_research_never_inherits_approval(tmp_path):
    import json
    from adaptive_document_agent.agent.decision_checkpoint import read_candidate
    draft = proposal()
    page = draft.pages[0].model_dump(exclude={'layout'})
    ex = draft.exhibits[0].model_dump(exclude={'layout'})
    old = dict(subject=draft.subject, opening=page, risks=page, decision=page,
               exhibits=[ex], coverage=draft.coverage)
    path = tmp_path/'draft.json'
    path.write_text(json.dumps(dict(operation='DecisionDraft', errors=[dict(response=json.dumps(old))])))
    (tmp_path/'run_summary.json').write_text(json.dumps(dict(original_sha256='example')))
    result = NS(document=NS(sha256='example'))
    candidate = read_candidate(path,result)
    assert candidate.exhibits == draft.exhibits and 'review' not in candidate.model_dump()
    result.document.sha256='different'
    with pytest.raises(ValueError, match='different source'):
        read_candidate(path,result)


def dense_page(words=40):
    page = proposal().narratives[0]
    page.points = [page.points[0].model_copy(update=dict(heading=h, text=('Margin '*words).strip()))
                   for h in ('Price', 'Costs', 'Earnings', 'Collection')]
    page.points[-1].exhibit = None
    page.points[-1].context_pages = [1]
    return page


@pytest.mark.parametrize('intro,after', [(0,0), (1,2), (2,3)])
def test_balanced_pagination_preserves_evidence_and_overview_boundary(intro, after):
    from adaptive_document_agent.services.decision_layout import editorial_fields, paginate_narratives
    result = evidence()
    original = proposal()
    original.pages[0] = dense_page()
    original.introduction_after = intro
    saved = original.model_dump()
    assert list(editorial_fields(original, standard_only=True))
    assert not list(editorial_fields(original))
    draft, offsets = paginate_narratives(original, 3)
    assert original.model_dump() == saved
    assert offsets == {'2':2} and draft.introduction_after == after
    assert [len(p.points) for p in draft.narratives] == [2,2]
    assert [q for p in draft.narratives for q in p.points] == original.pages[0].points
    assert all((p.title, p.takeaway) == (original.pages[0].title, original.pages[0].takeaway)
               for p in draft.narratives)
    assert draft.exhibits == original.exhibits and not list(editorial_fields(draft))
    check_plan(result, draft, catalogue(result), [1])
    assert paginate_narratives(draft, 4) == (draft, {})


def test_pagination_uses_only_unreserved_physical_pages():
    from adaptive_document_agent.services.decision_layout import editorial_fields, paginate_narratives
    from adaptive_document_agent.services.decision_evidence import page_budget
    result = evidence()
    result.presentation_plan.company.summary_pages = list(range(5))
    limit, _ = page_budget(result)
    assert limit == 13
    draft = proposal()
    draft.pages = [dense_page(), *[proposal().pages[0] for _ in range(10)], dense_page(), draft.pages[1]]
    assert paginate_narratives(draft, limit) == (draft, {})
    draft.pages.pop(1)
    expanded, offsets = paginate_narratives(draft, limit)
    assert offsets == {'2':2} and len(expanded.pages) == limit
    overflow = list(editorial_fields(expanded, standard_only=True))
    assert overflow and all(k.startswith('pages.11.points.') for k,*_ in overflow)
    assert not list(editorial_fields(expanded))
    assert expanded.pages[11].points == draft.pages[10].points
    check_plan(result, expanded, catalogue(result), [1])


def test_do_not_use_spare_pages_for_partial_or_impossible_splits():
    from adaptive_document_agent.services.decision_layout import editorial_fields, paginate_narratives
    draft = proposal()
    draft.pages[0] = dense_page(80)
    assert paginate_narratives(draft, 4) == (draft, {})
    expanded, offsets = paginate_narratives(draft, 5)
    assert offsets == {'2':1, '3':2, '4':3}
    assert not list(editorial_fields(expanded))
    draft.pages[0].points[0].text = 'Margin '*200
    assert paginate_narratives(draft, 10) == (draft, {})
    assert list(editorial_fields(draft))


def test_continuations_on_both_sides_of_overview_preserve_exhibit_order():
    from adaptive_document_agent.services.decision_layout import paginate_narratives
    draft = proposal()
    draft.pages = [dense_page(), draft.exhibits[0], dense_page()]
    draft.introduction_after = 1
    expanded, offsets = paginate_narratives(draft, 5)
    assert offsets == {'2':2, '5':2}
    assert expanded.introduction_after == 2
    assert expanded.pages[2] == draft.exhibits[0]
    result = evidence()
    check_plan(result, expanded, catalogue(result), [1])
