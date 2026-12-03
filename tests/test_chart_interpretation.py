import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.chart_interpretation import (
    ChartInterpretation, DRAFT_CODE, InterpretedExhibits, exhibit_assurance, proof_aliases,
    repair_interpretations, saved_draft,
)
from adaptive_document_agent.models.executive_brief import BriefQuote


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

    original = InterpretedExhibits(pages=[page('f1', 'a'), page('f2', 'b')], omissions={'f3': 'Redundant.'})
    proofs = {key: BriefQuote(page=n, text=text) for key, n, text in
              [('a', 1, 'Original first disclosure.'), ('b', 10, 'Original second disclosure.'),
               ('c', 12, 'Supporting remote disclosure.')]}
    catalog = {'f1': {'source_pages': [1]}, 'f2': {'source_pages': [11]}}
    corrected = page('f2', 'c').model_copy(update={'judgment': 'Funding depends on collections.'})
    def author(messages, schema, **kwargs):
        packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
        assert set(packet['owners']) == {'f2'}
        assert packet['original_passages'] == {'b': proofs['b'].text, 'c': proofs['c'].text}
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
