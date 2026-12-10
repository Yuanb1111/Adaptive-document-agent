from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent import chart_rate_attribution as rates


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
