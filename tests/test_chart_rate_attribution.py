from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent import chart_rate_attribution as rates


def test_final_caption_binds_the_separate_reported_cell_to_its_numeric_evidence(monkeypatch):
    from adaptive_document_agent.agent import chart_publication
    def render(message, paragraphs, drivers, observations, source_rows, *, result, rate_proofs):
        rate_proofs.extend([{'reported_observation_id':'printed-rate'}, {'source_page':7}])
        return 'Reported 12.1%; calculated 12.2%.', paragraphs
    monkeypatch.setattr(chart_publication, 'reader_copy', render)
    rows = [SimpleNamespace(id='first'), SimpleNamespace(id='last')]
    message, _, ids = chart_publication.bound_reader_copy('Calculated 12.2%.', [], [], rows, [], object())
    assert '12.1%' in message and ids == {'first', 'last', 'printed-rate'}


@pytest.mark.parametrize('fault', [None, 'different_table', 'forecast', 'other_row', 'other_column', 'no_cell', 'ambiguous'])
def test_source_chart_rate_stays_separate_from_recalculated_rate(monkeypatch, fault):
    metric = 'Distribution'
    inputs = [SimpleNamespace(id=k, table_id='chart') for k in ('a','b')]
    cell = SimpleNamespace(page=1, table_id='other' if fault=='different_table' else 'chart',
        row_label='Total' if fault=='other_row' else metric,
        column_label='CAGR 2023–2028E' if fault=='other_column' else 'CAGR 2019–2023',
        extraction_method='digital_chart_cell', bbox=None if fault=='no_cell' else (10,20,30,40), text='12.1%')
    reported = SimpleNamespace(id='rate', unit='percent', anomaly_notes=[], table_id='chart',
        period='2023–2028E' if fault=='forecast' else '2019–2023', dimensions={'chart_reported_cagr':metric},
        raw_value='12.1%', evidence=[cell], metric_original=metric+' CAGR')
    calc = dict(id='c',kind='cagr',metric=metric,display='12.2%',value=12.18,periods=['2019','2023'],
                observation_ids=['a','b'],source_pages=[1])
    monkeypatch.setattr(rates,'calculation_catalog',lambda _: {'c':calc})
    report = SimpleNamespace(observations=[reported] * (2 if fault=='ambiguous' else 1),
        charts=[SimpleNamespace(observation_ids=['a','b'])], document=SimpleNamespace(pages=[SimpleNamespace(page_number=1)]))
    text = 'Calculated CAGR for Distribution was 12.2% from 2019 to 2023.'
    proof = []
    answer = rates.corroborated_chart_rate(text, [], inputs, report, proofs=proof)
    if fault:
        assert answer == text and not proof
    else:
        assert answer.count('12.1%')==answer.count('12.2%')==1 and answer.count('from 2019 to 2023')==2
        assert proof[0]['reported_observation_id']=='rate' and proof[0]['normalized_source_excerpt']=='12.1%'
        shown = 'Reported Distribution CAGR — 2019–2023: 12.1%. '+text
        assert rates.corroborated_chart_rate(shown, [], [*inputs, reported], report)==shown


@pytest.mark.parametrize('fault', [None, 'other_subject', 'rate', 'period', 'currency',
                                    'amount', 'foreign_page', 'uncited', 'other_scope', 'no_chart', 'no_calculation'])
def test_reported_rate_requires_same_cited_subject_and_both_chart_endpoints(monkeypatch, fault):
    sentence = ('We recorded an increase in service revenue, which grew at a CAGR of 10.0% '
                'from USD1.0 million for the year ended June 30, 2022 '
                'to USD1.2 million for the year ended June 30, 2024.')
    original = sentence
    edits = {'other_subject': ('in service', 'in adjusted service'), 'rate': ('10.0%', '11.0%'),
             'period': ('June 30, 2024', 'May 31, 2024'), 'currency': ('USD1.2', 'EUR1.2'),
             'amount': ('USD1.2', 'USD1.5')}
    if fault in edits:
        sentence = sentence.replace(*edits[fault])
    quote = SimpleNamespace(page=2 if fault == 'foreign_page' else 1, text=sentence)
    driver = SimpleNamespace(scope='Margin' if fault == 'other_scope' else 'Service revenue',
                             description='The filing reports a CAGR.', proof_quotes=[quote])
    report = SimpleNamespace(charts=[] if fault == 'no_chart' else [SimpleNamespace(observation_ids=['a','b'])],
        document=SimpleNamespace(pages=[SimpleNamespace(page_number=1,
        text='Missing passage.' if fault == 'uncited' else sentence)]))
    obs = [SimpleNamespace(id='a', period='FY2022', currency='USD', unit='currency', value=1000000.0),
           SimpleNamespace(id='b', period='FY2024', currency='USD', unit='currency', value=1210000.0)]
    calc = dict(id='calc', kind='cagr', metric='Service revenue', display='10.0%', value=10.0,
                periods=['FY2022','FY2024'], observation_ids=['a','b'])
    monkeypatch.setattr(rates, 'calculation_catalog', lambda observations: {} if fault == 'no_calculation' else {'calc':calc})
    monkeypatch.setattr(rates, '_column_closing', lambda o, duration, year, pages, dates: year + '-06-30')
    caption = 'Calculated CAGR for Service revenue was 10.0% from FY2022 to FY2024.'
    proofs = []
    output = rates.corroborated_chart_rate(caption, [driver], obs, report, proofs=proofs)
    if fault:
        assert output == caption and not proofs
    else:
        assert output.count('10.0%') == 2 and output.count('year ended June 30, 2024') == 2
        assert proofs[0]['normalized_source_excerpt'] in original
        assert proofs[0]['source_page'] == 1 and proofs[0]['endpoint_observations'] == ['a', 'b']
