import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_interpretation import (
    ChartInterpretation, DRAFT_CODE, ExhibitCopy, InterpretedExhibits, exhibit_assurance, proof_aliases,
    repair_interpretations, saved_draft, write_selected_exhibits,
)
from adaptive_document_agent.models.executive_brief import BriefQuote


def test_source_date_feedback_distinguishes_fiscal_years_from_exact_cited_dates():
    from adaptive_document_agent.agent.source_context_periods import source_date_feedback
    text = 'Reports a change from June 30, 2024 to June 30, 2025.'
    periods = ['FY2024', 'FY2025', '2024-06-30']
    assert source_date_feedback('Reported trend', text, periods)['unbound_calendar_dates'] == ['2025-06-30']
    assert source_date_feedback('Reported trend', text, [*periods, '2025-06-30']) is None


def test_exhibit_overflow_preserves_all_standalone_and_driver_proof():
    refs = [f'p{i}.1' for i in range(10)]
    driver = dict(scope='Sales', description='Demand affected sales.', passages=refs[-2:])
    values = dict(judgment='Review demand.', qualification='Timing can vary.', passages=refs, drivers=[driver])
    exhibit = ExhibitCopy.model_validate(values)
    assert exhibit.passages == refs[:8]
    assert exhibit.drivers[0].passages == refs[-2:]
    assert values['passages'] == refs
    assert ExhibitCopy.model_validate({**values, 'passages': refs[-2:]}).passages == refs[-2:]
    all_nested = ExhibitCopy.model_validate({**values, 'drivers': [{**driver, 'passages': refs}]})
    assert all_nested.passages == refs[:1]
    assert all_nested.drivers[0].passages == refs
    with pytest.raises(ValidationError, match='passages'):
        ExhibitCopy.model_validate({**values, 'drivers': [{**driver, 'passages': refs[-1:]}]})
    with pytest.raises(ValidationError, match='description'):
        ExhibitCopy.model_validate({**values, 'drivers': [{**driver, 'description': ''}]})


@pytest.mark.parametrize('invalid_source', [False, True])
def test_overlong_driver_repair_changes_only_its_description(invalid_source):
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    driver = dict(scope='Prior year', description='Original complete source explanation. ' * 20,
                  passages=[] if invalid_source else ['p2.1'])
    page = dict(judgment='Review cash demand.', qualification='The timing varies.', passages=['p1.1'])
    raw = dict(f2={**page, 'drivers': [driver]}, f1=page)
    operations = []

    def generate(messages, schema, **kwargs):
        operations.append(schema.__name__)
        if schema.__name__ == 'SelectedExhibitCopy':
            usage = SimpleNamespace(finish_reason='stop', model_dump=lambda **kw: {})
            response = SimpleNamespace(text=json.dumps(raw), usage=usage, attempts=[])
            raise LLMStructuredOutputError('Schema validation failed', response=response)
        assert list(schema.model_fields) == ['edit_1']
        assert messages[0]['content'] == 'Complete original source packet'
        assert 'p2.1' in messages[-1]['content']
        return schema(edit_1='Reported seasonal cash needs.')

    args = (SimpleNamespace(generate_structured=generate), [dict(role='user', content='Complete original source packet')],
            ['f1', 'f2'], {'f3': 'Covered elsewhere.'})
    if invalid_source:
        with pytest.raises(LLMStructuredOutputError):
            write_selected_exhibits(*args)
        assert operations == ['SelectedExhibitCopy']
    else:
        authored = write_selected_exhibits(*args)
        assert operations == ['SelectedExhibitCopy', 'ExhibitDriverDescriptions']
        assert [p.finding for p in authored.pages] == ['f1', 'f2']
        assert authored.pages[0].model_dump(exclude={'finding', 'drivers'}) == page
        assert authored.pages[1].drivers[0].model_dump() == {**driver, 'description': 'Reported seasonal cash needs.'}


def test_selected_calculation_requires_the_original_task_complete_input_series_and_recomputed_value():
    from adaptive_document_agent.agent.chart_series_context import selected_rate
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog
    from tests.test_scoped_presentation_recovery import _linked_result
    case = _linked_result()
    insight = case.insights[0].model_copy(update={'kind':'calculated_result'})
    primary = set(case.analysis_results[0].input_observation_ids)
    catalog = calculation_catalog(case.observations)
    calc = next(c for c in catalog.values() if c['kind']=='percentage_change')
    case.analysis_results[0].result = calc['value']
    assert selected_rate(case, insight, primary) == (calc['id'],
        f"Calculated percentage change: {calc['display']} from {calc['periods'][0]} to {calc['periods'][-1]}.")
    assert selected_rate(case, insight, set()) is None
    assert selected_rate(case, insight.model_copy(update={'kind':'reported_fact'}), primary) is None
    case.analysis_results[0].result += .01
    assert selected_rate(case, insight, primary) is None


def test_correction_preserves_other_exhibits_and_the_complete_literal_proof():
    def page(ref, proof):
        return ChartInterpretation(finding=ref, judgment='Cash conversion matters for funding.',
                                   qualification='Seasonality limits the comparison.', passages=[proof])

    second = page('f2', 'b').model_dump()
    second['drivers'] = [dict(scope='Collections', description='The source attributes the change to timing.',
                              passages=['remote'])]
    original = InterpretedExhibits(pages=[page('f1', 'a'), second], omissions={'f3': 'Redundant.'})
    proofs = {key: BriefQuote(page=n, text=text) for key, n, text in
              [('a', 1, 'Original first disclosure.'), ('b', 10, 'Original second disclosure.'),
               ('c', 12, 'Supporting nearby disclosure.'), ('remote', 250, 'Original driver disclosure.')]}
    catalog = {'f1': {'source_pages': [1]}, 'f2': {'source_pages': [11]}}
    corrected = page('f2', 'c').model_copy(update={'judgment': 'Funding depends on collections.'})
    def author(messages, schema, **kwargs):
        packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
        assert set(packet['owners']) == {'f2'}
        assert packet['original_passages'] == {key: proofs[key].text for key in ('b', 'c', 'remote')}
        return schema(pages=[corrected])

    args = (original, {'f2': 'Explain working capital.'}, catalog, proofs, [], 'Use the verified exhibit.')
    result = repair_interpretations(SimpleNamespace(generate_structured=author), *args)
    assert result.pages == [original.pages[0], corrected]
    assert result.omissions == original.omissions
    wrong = SimpleNamespace(generate_structured=lambda messages, schema, **kwargs: schema(pages=[page('f1', 'a')]))
    with pytest.raises(ValueError, match='complete requested finding'):
        repair_interpretations(wrong, *args)


def test_short_source_ids_and_unapproved_checkpoint_require_identical_input():
    source = [BriefQuote(page=n, text='Physical source paragraph ' + str(i)) for i, n in enumerate([11, 7, 11])]
    assert proof_aliases(dict(enumerate(source))) == dict(zip(['p11.1', 'p7.1', 'p11.2'], source))
    page = ChartInterpretation(finding='f1', judgment='Consider the funding needs.',
                               qualification='The timing is uncertain.', passages=['p11.2'])
    draft = InterpretedExhibits(pages=[page], omissions={})
    data = dict(signature='matching', draft=draft.model_dump(), final_presentation_approval=False)
    warning = SimpleNamespace(code=DRAFT_CODE, message=json.dumps(data))
    result = SimpleNamespace(validation_warnings=[warning])
    assert saved_draft(result, 'matching') == draft
    assert saved_draft(result, 'changed') is None
    warning.message = json.dumps(dict(data, final_presentation_approval=True))
    assert saved_draft(result, 'matching') is None


def test_split_duration_geometry_and_stale_annual_labels():
    from adaptive_document_agent.extraction.borderless_layout import SourceLine
    from adaptive_document_agent.extraction.period_header_geometry import conflicting_period_header, geometric_periods
    def tier(text, left, right):
        return SourceLine(text, [(0, len(text), left, right)])
    sources = [tier('For the nine', 180, 220), tier('months ended', 177, 223),
               SourceLine('For the year ended December 31, September 30,',
                          [(0, 31, 50, 150), (32, 45, 177, 223)])]
    years = SourceLine('2021 2022 2023 2024', [(5*i,5*i+4,40+i*50,60+i*50) for i in range(4)])
    result = geometric_periods(sources, years, 4)
    assert result == ['FY2021', 'FY2022', 'FY2023', '9M2024']
    lines = [s.text for s in [*sources, years]]
    assert not conflicting_period_header(lines, result)
    assert conflicting_period_header(lines, [*result[:-1], 'FY2024'])
    assert conflicting_period_header(['For the year ended/As of December 31,', years.text], result)
    assert not conflicting_period_header(['Sales rose in the first nine months.', years.text], result)


def test_exhibit_assurance_only_labels_periods_with_unanimous_explicit_marks():
    rows = [dict(period=p, assurance=s) for p, s in [('FY2022','audited'), ('FY2022','unknown'),
                   ('2024-09-30','unknown'), ('2024-12-31','unaudited'), ('2024-12-31','unaudited')]]
    assert exhibit_assurance(rows) == '2024-12-31 (unaudited)'


@pytest.mark.parametrize(('clause','term','expected'), [
    ('Meet obligations as they fall due', 'fall', True),
    ('Margins fell due to pricing', 'fell', False),
    ('Reassess if subsequent disclosures show those risks easing or worsening', 'easing', True),
    ('Reassess if subsequent disclosures show those risks easing or worsening', 'worsening', True),
    ('The stance would strengthen if audited results show sustained earnings without material margin deterioration',
     'deterioration', True),
    ('The margin deterioration was material', 'deterioration', False),
    ('Test the unit cost while distinguishing total spending for network growth from price pressure', 'growth', True),
    ('Distinguish reported network growth from price pressure', 'growth', False),
])
def test_conditional_direction_is_distinct_from_historical_fact(clause,term,expected):
    from adaptive_document_agent.validation.direction_scope import nonhistorical_direction
    i=clause.index(term)
    assert nonhistorical_direction(clause,i,i+len(term)) is expected
