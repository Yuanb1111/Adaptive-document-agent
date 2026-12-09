from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_duration_copy import period_only_duration_comparisons


@pytest.mark.parametrize('condition', ['matching', 'direction', 'different value', 'foreign page',
                                       'another measure', 'duplicate', 'missing quote', 'unbound unit', 'scale'])
def test_period_copy_requires_distinct_exact_displayed_duration_cells(condition):
    text = 'The source reports that Service delay decreased from 12 days in 2023 to 9 days in 2024 due to capacity.'
    proof = text
    rows = [NS(table_id='t', row_id=1, value=v, raw_value=str(v), period='FY'+str(y), anomaly_notes=[],
               validation_status='valid', unit='days', metric_original='Service delay', entity='e',
               dimensions={}, category_dimensions={}, unit_scale=1, evidence=[NS(page=3)]) for y,v in [(2023,12),(2024,9)]]
    if condition=='direction': text=text.replace('decreased','increased')
    if condition=='different value': rows[1].raw_value='8'
    if condition=='foreign page': rows[0].evidence=[NS(page=2)]
    if condition=='another measure': rows[0].metric_original='Order delay'
    if condition=='duplicate': rows=rows+[rows[1]]
    if condition=='missing quote': proof=proof.replace('12 days in 2023','12 days')
    if condition=='unbound unit': text=text.replace('9 days','9 hours')
    if condition=='scale': rows[0].unit_scale=100
    actual=period_only_duration_comparisons(text,[NS(page=3,text=proof)],rows)
    assert actual==(text.replace('12 days in 2023 to 9 days in 2024','2023 to 2024') if condition=='matching' else text)
