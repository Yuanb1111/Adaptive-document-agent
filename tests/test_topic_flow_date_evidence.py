"""An explicitly dated topic interval must belong to each selected source cell."""
import pytest

from adaptive_document_agent.agent.presentation_topic_selector import PresentationTopicSelector
from adaptive_document_agent.models import Observation, PresentationTopic, PresentationTopicSelection, SourceEvidence
from tests.test_brief_targeted_contract_v147 import geometry_alias_case


def test_caption_expansion_uses_only_the_source_cells_verified_closing():
    from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions
    result, rows, _ = case()
    literal = 'Fees — 9M2023 (unaudited): example; 9M2024: example.'
    actual = expand_bound_flow_captions(literal, rows, result)
    assert actual == 'Fees — nine months ended November 15, 2023 (unaudited): example; nine months ended November 15, 2024: example.'
    rows[0].evidence[0].table_id = 'unrelated'
    assert expand_bound_flow_captions(literal, rows, result).startswith('Fees — 9M2023 (unaudited):')


def test_explicit_assurance_stays_with_its_verified_flow_window_and_column():
    from adaptive_document_agent.agent.retained_page_sources import _check_explicit_period_assurance as check
    result, rows, _ = case()
    rows[0].audited_status = 'unaudited'
    text = 'For the nine months ended 2023-11-15 (unaudited), the source reports activity.'
    check(text, rows, result=result)
    for other in (text.replace('nine', 'six'), text.replace('11-15', '11-16'),
                  text.replace('unaudited','audited'), text.replace('2023','2024'),
                  text.replace('nine months ended ', 'date ')):
        with pytest.raises(ValueError):
            check(other, rows, result=result)
    mixed = [*rows, rows[0].model_copy(update={'audited_status':'unknown'})]
    with pytest.raises(ValueError):
        check(text, mixed, result=result)
    rows[0].evidence[0].table_id = 'unrelated'
    with pytest.raises(ValueError):
        check(text, rows, result=result)


def test_interim_caption_states_signed_direction_only_for_two_verified_closings():
    from adaptive_document_agent.agent.chart_series_context import interim_comparison
    result, rows, _ = case()
    for row, value in zip(rows, [-12.,-45.]):
        row.value = value
    annual = rows[0].model_copy(update={'id':'annual','period':'FY2023'})
    result.observations = [annual,*rows]
    source = [dict(id=o.id,amount_literal=str(o.value)) for o in rows]
    ids, sentence = interim_comparison(result, {annual.id}, source)
    assert ids == [o.id for o in rows] and 'became more negative from 9M2023 to 9M2024' in sentence
    assert '-12.0' in sentence and '-45.0' in sentence
    rows[1].evidence[0].table_id = 'unrelated'
    _, unbound = interim_comparison(result, {annual.id}, source)
    assert 'became more negative' not in unbound


@pytest.mark.parametrize(('signed_values','direction'), [((-12.,-45.),'increased'),((-45.,-12.),'decreased')])
@pytest.mark.parametrize('metric', ['Cash used in operating activities', 'Cash generated from/(used in) operating activities'])
def test_outflow_caption_preserves_exact_amounts_and_requires_an_explicit_cash_use(signed_values, direction, metric):
    from adaptive_document_agent.agent.chart_series_context import interim_comparison, reader_cash_use
    result, rows, _ = case()
    for row, value in zip(rows, signed_values):
        row.metric_original = metric
        row.unit, row.currency, row.value = 'currency', 'USD', value
    annual = rows[0].model_copy(update={'id':'annual','period':'FY2023'})
    result.observations = [annual,*rows]
    source = [dict(id=o.id, amount_literal=str(o.value)) for o in rows]
    _, caption = interim_comparison(result, {annual.id}, source)
    shown = reader_cash_use(caption, result.observations, source, result)
    assert shown.startswith('The amount of cash used in operating activities ' + direction + ' from 9M2023 to 9M2024')
    assert shown.split(' — ')[1] == caption.split(' — ')[1]
    lead, _, values = caption.partition(' — ')
    cells = [metric + ' — ' + s + '.' for s in values.removesuffix('.').split('; ')]
    separate = ' '.join([*cells, lead + '.'])
    assert ('cash used in operating activities ' + direction) in reader_cash_use(separate, result.observations, source, result)
    assert reader_cash_use(cells[0] + ' ' + lead + '.', result.observations, source, result) == cells[0] + ' ' + lead + '.'
    wrong = caption.replace('9M2023','6M2023',1)
    assert reader_cash_use(wrong, result.observations, source, result) == wrong
    for row in result.observations:
        row.metric_original = 'Net increase/(decrease) in cash and cash equivalents'
    _, balance = interim_comparison(result, {annual.id}, source)
    assert reader_cash_use(balance, result.observations, source, result) == balance


def test_both_comparison_endpoints_require_matching_cell_geometry():
    from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions, normalize_bound_comparisons
    result, rows, _ = case()
    text = 'Receipts increased from 9M2023 to 9M2024.'
    assert expand_bound_flow_captions(text, rows, result) == (
        'Receipts increased from the nine months ended November 15, 2023 to the nine months ended November 15, 2024.')
    expanded = expand_bound_flow_captions(text, rows, result)
    assert normalize_bound_comparisons(expanded, rows, result) == text
    shifted = expanded.replace('15, 2024', '16, 2024')
    assert normalize_bound_comparisons(shifted, rows, result) == shifted
    for other in [rows[:1], rows[1:], []]:
        assert expand_bound_flow_captions(text, other, result) == text
    mismatch = text.replace('9M2023', 'FY2023')
    assert expand_bound_flow_captions(mismatch, rows, result) == mismatch
    rows[1].period_end = '2024-11-30'
    assert expand_bound_flow_captions(text, rows, result) == text
    assert normalize_bound_comparisons(expanded, rows, result) == expanded


def test_annual_comparison_does_not_infer_a_calendar_year_end():
    from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions, normalize_bound_comparisons
    result, rows, _ = case()
    page = result.document.pages[0]
    table = page.tables[0]
    table.column_periods = [None, '9M2023', 'FY2023', 'FY2024']
    table.raw_header_lines = ['Nine months ended November 15, Year ended March 31,', '2023 2023 2024']
    page.text = '\n'.join(table.raw_header_lines) + '\nProgramme fees 100 1250 1475'
    page.text_blocks[0]['lines'][:3] = [
        {'text': 'Nine months ended November 15,', 'bbox': [80, 12, 120, 22]},
        {'text': 'Year ended March 31,', 'bbox': [225, 12, 275, 22]}]
    for row in rows:
        row.period = table.column_periods[row.column_id]
        row.period_type, row.period_basis = 'fiscal_year', 'FY'
    text = 'Fees grew from FY2023 to FY2024.'
    expanded = 'Fees grew from the year ended March 31, 2023 to the year ended March 31, 2024.'
    assert expand_bound_flow_captions(text, rows, result) == expanded
    assert normalize_bound_comparisons(expanded, rows, result) == text
    wrong = expanded.replace('March', 'December')
    assert normalize_bound_comparisons(wrong, rows, result) == wrong
    page.text_blocks = []
    assert expand_bound_flow_captions(text, rows, result) == text
    assert normalize_bound_comparisons(expanded, rows, result) == expanded


def test_automatic_direction_repairs_read_proven_endpoints_without_rewriting_display_copy(monkeypatch):
    from adaptive_document_agent.models import PresentationPlan, PresentationSlide
    from adaptive_document_agent.validation.claim_validator import ClaimValidator, repair_presentation_plan
    from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions
    result, rows, _ = case()
    for row in rows:
        row.value = float(row.raw_value)
        row.period_type, row.period_basis = 'interim_flow', '9M'
    ids = [row.id for row in rows]
    compact = 'Calculated increase in Programme fees was 18% from 9M2023 to 9M2024.'
    displayed = expand_bound_flow_captions(compact, rows, result)
    assert displayed != compact
    plan = PresentationPlan(title='Assessment', slides=[PresentationSlide(id='fees', slide_type='analysis',
        title='Programme fees', message=displayed, bullets=[displayed],
        observation_ids=ids, bullet_observation_ids=[ids])])
    seen = []
    validate = ClaimValidator.validate_slide
    def observe(self, part, selected):
        seen.extend([part.message, *part.bullets])
        return validate(self, part, selected)
    monkeypatch.setattr(ClaimValidator, 'validate_slide', observe)
    updated, repairs = repair_presentation_plan(plan, rows, result=result)
    assert not repairs
    assert compact in seen and displayed not in seen
    assert updated.slides[0].bullets == [displayed] and updated.slides[0].message == displayed
    seen.clear()
    rows[0].evidence[0].table_id = 'unrelated'
    ClaimValidator(result=result).validate_plan(plan, rows)
    assert displayed in seen and compact not in seen


def case():
    result, _ = geometry_alias_case()
    table = result.document.pages[0].tables[0]
    observations = [Observation(id=f'o{column}', metric_original='Programme fees',
        raw_value=table.rows[0].cells[column], period=table.column_periods[column], confidence=1,
        table_id=table.table_id, row_id=0, column_id=column, evidence=[SourceEvidence(page=1,
        table_id=table.table_id, row_label='Programme fees', text=table.rows[0].cells[column],
        extraction_method='table', confidence=1)]) for column in (2, 3)]
    topic = PresentationTopic(id='fees', title='Fees', rationale='Compare the matching reporting periods.',
        takeaway='Fees changed.', question='How did fees change for the nine months ended November 15, 2023 and 2024?',
        series_ids=['fees'])
    return result, observations, PresentationTopicSelection(topics=[topic])


@pytest.mark.parametrize('change', [None, 'smaller', 'unbound', 'wrong_amount', 'wrong_header', 'date', 'currency'])
def test_cash_use_can_compare_original_compact_columns_without_assigning_calendar_dates(change):
    from adaptive_document_agent.agent.chart_series_context import interim_comparison, reader_cash_use
    from adaptive_document_agent.services.source_amount_literal import source_amount_literal
    result, rows, _ = case()
    page = result.document.pages[0]
    table = page.tables[0]
    table.raw_header_lines = ['FY2023 9M2023 9M2024']
    table.column_currencies = [None, 'USD', 'USD', 'USD']
    table.column_scales = [None, 1, 1, 1]
    table.rows[0].cells[0] = 'Cash used in financing activities'
    for row, amount in zip(rows, (16, 8 if change == 'smaller' else 42)):
        row.metric_original = row.evidence[0].row_label = table.rows[0].cells[0]
        row.unit, row.currency, row.value = 'currency', 'USD', -amount
        row.unit_scale, row.raw_unit = 1, 'USD'
        row.period_type, row.period_basis = 'interim_flow', '9M'
        row.validation_status = 'valid'
        row.evidence[0].column_label = table.headers[row.column_id]
        row.raw_value = row.evidence[0].text = table.rows[0].cells[row.column_id] = f'({amount})'
    page.text = table.raw_header_lines[0] + '\n' + ' '.join(table.rows[0].cells)
    page.text_blocks = []
    annual = rows[0].model_copy(update={'id':'annual','period':'FY2023','column_id':1})
    result.observations = [annual,*rows]
    source = [dict(id=o.id, amount_literal=source_amount_literal(o)) for o in rows]
    if change == 'unbound':
        rows[1].evidence[0].table_id = 'other'
    elif change == 'wrong_amount':
        source[0]['amount_literal'] = '(USD 23)'
    elif change == 'wrong_header':
        page.text = page.text.replace('9M2024', '3M2024')
    elif change == 'date':
        rows[1].period_end = '2024-03-31'
    elif change == 'currency':
        table.column_currencies[3] = 'EUR'
    _, caption = interim_comparison(result, {annual.id}, source)
    assert '9M2023' in caption and '9M2024' in caption
    shown = reader_cash_use(caption, result.observations, source, result)
    if change in (None, 'smaller'):
        direction = 'decreased' if change == 'smaller' else 'increased'
        assert f'{direction} from 9M2023 to 9M2024' in shown
        assert shown.split(' — ')[1] == caption.split(' — ')[1]
    else:
        assert shown == caption


def test_source_bound_nonstandard_closing_date_accepts_coordinated_years_without_rewriting_copy():
    result, rows, selection = case()
    before = selection.model_dump_json()
    PresentationTopicSelector._validate(selection, {'fees':rows}, result=result)
    assert selection.model_dump_json() == before


@pytest.mark.parametrize('source_day', ['15', '14'])
def test_versioned_planner_reviews_and_compiles_a_date_only_with_current_source_geometry(source_day):
    from adaptive_document_agent.agent.presentation_planner import PresentationPlanner
    from adaptive_document_agent.agent.presentation_topic_selector import series_directory
    from adaptive_document_agent.agent.topic_evidence_review import TopicEvidenceReview

    result, rows, selection = case()
    for row in rows:
        row.value = float(row.raw_value)
        row.period_type = 'interim_flow'
        row.period_basis = '9M'
    result.observations = rows
    result.pipeline_version = 'test'
    result.presentation_topics = selection
    page = result.document.pages[0]
    table = page.tables[0]
    table.raw_header_lines = [line.replace('November 15', f'November {source_day}') for line in table.raw_header_lines]
    page.text = page.text.replace('November 15', f'November {source_day}')
    for line in page.text_blocks[0]['lines']:
        line['text'] = line['text'].replace('November 15', f'November {source_day}')
    series_id, = series_directory(result)[1]
    topic = selection.topics[0]
    topic.series_ids = [series_id]
    calls = []

    class Reviewer:
        def generate_structured(self, messages, response_model, **kwargs):
            assert response_model is TopicEvidenceReview
            assert topic.question in messages[-1]['content']
            calls.append(response_model)
            return response_model(decisions=[dict(topic_id=topic.id, supported=True,
                reason='The selected fee cells belong to both nine-month columns.')])

    if source_day == '14':
        with pytest.raises(ValueError, match='unsupported numeric claims'):
            PresentationPlanner(Reviewer()).plan(result)
        assert not calls
    else:
        plan = PresentationPlanner(Reviewer()).plan(result)
        slide, = [slide for slide in plan.slides if slide.slide_type == 'analysis']
        assert slide.analytical_question == topic.question
        assert set(slide.observation_ids) == {row.id for row in rows}
        assert calls == [TopicEvidenceReview]


@pytest.mark.parametrize('fault', ['wrong_month','wrong_day','annual_date','wrong_duration','extra_year',
    'wrong_table','wrong_column','wrong_value','wrong_row','unowned_peer','no_geometry','unrelated_date',
    'fiscal_year','conflicting_metadata','split_fields'])
def test_explicit_date_cannot_borrow_an_annual_or_unowned_header(fault):
    result, rows, selection = case()
    topic = selection.topics[0]
    if fault in {'wrong_month','wrong_day','annual_date','wrong_duration','extra_year'}:
        old, new = {'wrong_month':('November','October'), 'wrong_day':('15','14'),
            'annual_date':('November 15','December 31'), 'wrong_duration':('nine','six'),
            'extra_year':('2023 and 2024','2022 and 2024')}[fault]
        topic.question = topic.question.replace(old, new)
    elif fault == 'wrong_table':
        rows[0].evidence[0].table_id = 'foreign'
    elif fault == 'wrong_column':
        rows[0].column_id = 1
    elif fault == 'wrong_value':
        rows[0].raw_value = '500'
    elif fault == 'wrong_row':
        rows[0].evidence[0].row_label = 'Other fees'
    elif fault == 'unowned_peer':
        rows.append(rows[0].model_copy(update={'id':'other','column_id':None}))
    elif fault == 'no_geometry':
        result.document.pages[0].text_blocks = []
    elif fault == 'fiscal_year':
        rows[0].period_type = 'fiscal_year'
    elif fault == 'conflicting_metadata':
        rows[0].period_end = '2023-12-31'
    elif fault == 'split_fields':
        topic.question = 'How did fees change in the nine months ended'
        topic.rationale = 'November 15, 2023 and 2024?'
    else:
        topic.question += ' Did it launch on November 15, 2024?'
    with pytest.raises(ValueError, match='unsupported numeric claims'):
        PresentationTopicSelector._validate(selection, {'fees':rows}, result=result)


def test_two_possible_closings_for_a_duration_and_year_cannot_grant_either_date(monkeypatch):
    from adaptive_document_agent.agent import brief_period_geometry
    result, rows, selection = case()
    original = brief_period_geometry.table_flow_closings
    monkeypatch.setattr(brief_period_geometry, 'table_flow_closings',
        lambda page, table: original(page, table) | {(9, '2023-10-15')})
    with pytest.raises(ValueError, match='unsupported numeric claims'):
        PresentationTopicSelector._validate(selection, {'fees':rows}, result=result)
