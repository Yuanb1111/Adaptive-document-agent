from types import SimpleNamespace

import pytest
from adaptive_document_agent.agent import omitted_exhibit


@pytest.mark.parametrize('reason,eligible', [
    ('Include finding_ab before the redundant chart.', {'finding_ab'}),
    ('No discussion of finding_abc.', set()),
    ('Include finding_b because of its coverage.', set()),
    ('Include finding_c.', set()),
])
def test_unwritten_replacement_requires_exact_reviewed_id_and_eligible_original_chart(monkeypatch, reason, eligible):
    ids = ['finding_ab', 'finding_b', 'finding_c']
    record = dict(chart_interpretation=True, selection=dict(decisions=[
        dict(insight_id=i, decision='include' if i == 'finding_b' else 'omit') for i in ids]))
    context = dict(findings=[dict(insight=dict(id=i), selectable=i != 'finding_c') for i in ids])
    monkeypatch.setattr(omitted_exhibit, 'native_exhibits', lambda *args: dict.fromkeys(ids, 'chart'))
    review = SimpleNamespace(omissions_accepted=False, omission_reason=reason)
    assert set(omitted_exhibit.named_exhibits(None, context, record, review)) == eligible
    review.omissions_accepted = True
    assert not omitted_exhibit.named_exhibits(None, context, record, review)
