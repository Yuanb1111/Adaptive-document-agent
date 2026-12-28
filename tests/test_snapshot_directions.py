from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.chart_exhibit_evidence import snapshot_directions


def _rows():
    fields = dict(metric_original='Deposits', unit='currency', currency='USD', unit_scale=1000,
                  raw_unit='USD thousand', unit_family='currency', period_type='point_in_time',
                  table_id='t', row_id=3, entity='issuer', dimensions={}, category_dimensions={},
                  validation_status='valid', anomaly_notes=[])
    return [SimpleNamespace(**fields, id=str(i), raw_value=str(v), value=1000*v, as_of_date=iso,
                            period=period) for i, (period, iso, v) in enumerate([
        ('31 Dec 2022', '2022-12-31', 14), ('31 Dec 2023', '2023-12-31', 51),
        ('30 Jun 2024', '2024-06-30', 34)])]


def _caption(rows, ids=('0','1','2')):
    return snapshot_directions(SimpleNamespace(observations=rows), {'0','1','2'},
                               SimpleNamespace(observation_ids=ids))


def test_balance_reversal_is_bound_to_the_two_distinct_plotted_intervals():
    rows = _rows()
    assert _caption(rows[::-1]) == ('Deposits increased from 31 Dec 2022 to 31 Dec 2023. '
                                    'Deposits decreased from 31 Dec 2023 to 30 Jun 2024.')
    rows[0].raw_value, rows[0].value = '(14)', -14000
    rows[1].raw_value, rows[1].value = '(51)', -51000
    assert 'became more negative' in _caption(rows)
    assert not _caption(rows, ['0', '1'])


@pytest.mark.parametrize('changes', [
    dict(as_of_date='2024-06-30'), dict(period='FY2023'), dict(period_type='fiscal_year'),
    dict(row_id=2), dict(raw_value='(51)'), dict(currency='CAD'), dict(dimensions={'basis':'different'}),
    dict(unit_scale=1), dict(validation_status='invalid'), dict(entity='other'), dict(anomaly_notes=['flag']),
    dict(period='31 Feb 2023', as_of_date='2023-02-31')])
def test_unsupported_period_source_or_comparison_has_no_direction(changes):
    rows = _rows()
    vars(rows[1]).update(changes)
    assert not _caption(rows)
