"""A correction pass has fixed obligations and still requires an independent verdict."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent import decision_edition
from adaptive_document_agent.agent.decision_disclosures import ExhibitChange, revise_disclosures
from adaptive_document_agent.models.decision import ReviewCheck
from adaptive_document_agent.services.decision_compiler import approved_record, restore
from adaptive_document_agent.services.decision_evidence import checked_edition, digest
from adaptive_document_agent.services.decision_scope import review_checklist
from tests.test_decision_review import agenda, verdict
from tests.test_decision_statements import correction


def mixed(agenda):
    data, parent, review, patch = correction(agenda)
    review.findings.append(verdict('minor').findings[0].model_copy(
        update={'authored_pages': [2], 'correction': 'Explain volatility.'}))
    patch.verdict = digest(review.model_dump())
    exhibit = deepcopy(parent['record']['draft']['pages'][1])
    exhibit['implication'] = 'Costs can fluctuate.'
    patch.exhibits.append(ExhibitChange(page=2, replacement=exhibit))
    return data, parent, review, patch


def test_graded_corrections_keep_every_commitment_and_visible_location(agenda, monkeypatch):
    data, parent, review, patch = mixed(agenda)
    saved = revise_disclosures(data, parent, review, patch)
    draft, rows, record = restore(data, saved)
    monkeypatch.setattr(decision_edition, '_context', lambda _: {'previous_findings': ['Old draft']})
    packet = decision_edition.review_inputs(data, draft, rows, record)
    assert 'unused_catalogue' not in packet and 'previous_findings' not in packet
    assert packet['physical_pages'] == {1:'Source USD15'}
    assert packet['visible_exhibits'].keys() == {'1'}
    checks = packet['review_checklist']
    assert list(checks) == ['D1', 'D2', 'R1', 'R2']
    assert checks['R1']['authored_locations'] == ['1.2']
    assert checks['R2']['authored_locations'] == ['2']
    assert record['review_scope']['parent'] == parent['checksum']
    assert parent['record']['review'] is None
    positive = verdict('suggestion')
    positive.checks = [ReviewCheck(id=k, verified=True, basis='Checked against page one.') for k in checks]
    data.decision_edition = approved_record(data, saved, positive)
    assert checked_edition(data)[0] == draft
    data.decision_edition['review_scope']['repairs'][0]['correction'] = 'Changed.'
    with pytest.raises(ValueError, match='stale'):
        checked_edition(data)


@pytest.mark.parametrize('case', ['missing', 'duplicate', 'unknown', 'unresolved', 'contradiction', 'refused'])
def test_totals_do_not_override_individual_checks(agenda, case):
    data, parent, review, patch = mixed(agenda)
    saved = revise_disclosures(data, parent, review, patch)
    response = verdict('major' if case == 'contradiction' else 'minor')
    response.checks = [ReviewCheck(id=k, verified=True, basis='Source checked.')
                       for k in review_checklist(saved['record'])]
    if case == 'missing':
        response.checks.pop()
    if case == 'duplicate':
        response.checks[-1] = response.checks[0]
    if case == 'unknown':
        response.checks[-1].id = 'D99'
    if case == 'unresolved':
        response.checks[0].verified = False
    if case == 'refused':
        response.accepted = False
    with pytest.raises(ValueError):
        approved_record(data, saved, response)


@pytest.mark.parametrize('case', ['untouched', 'noop', 'suggestion', 'unknown_source', 'critical'])
def test_cannot_skip_a_minor_or_change_unrelated_pages(agenda, case):
    data, parent, review, patch = mixed(agenda)
    if case == 'untouched':
        patch.exhibits.clear()
    if case == 'noop':
        patch.exhibits[0].replacement.implication = parent['record']['draft']['pages'][1]['implication']
    if case in ('suggestion', 'critical'):
        review.findings[1].severity = case
    if case == 'unknown_source':
        review.findings[1].physical_sources = [99]
    patch.verdict = digest(review.model_dump())
    with pytest.raises(ValueError):
        revise_disclosures(data, parent, review, patch)


@pytest.mark.parametrize('case', ['agenda', 'removed', 'target', 'correction'])
def test_scoped_checkpoint_rejects_changes_even_with_recomputed_outer_checksum(agenda, case):
    data, parent, review, patch = mixed(agenda)
    saved = revise_disclosures(data, parent, review, patch)
    record = saved['record']
    scope = record['review_scope']
    if case == 'agenda':
        scope['agenda'] = 'other'
    if case == 'removed':
        del record['review_scope']
    if case == 'target':
        scope['repairs'][0]['targets'] = [[20, 0]]
    if case == 'correction':
        scope['repairs'][0]['correction'] = 'New criterion'
    saved['checksum'] = digest(record)
    with pytest.raises(ValueError):
        restore(data, saved)


def test_restored_source_labels_survive_later_corrections(agenda):
    data = agenda[0]
    row = data.document.pages[0].tables[0].rows[0]
    row.cells[0] = 'Original measure'
    for item in data.observations:
        if item.row_id == 0:
            item.evidence[0].row_label = item.metric_original = 'Original measure'
    data, parent, review, patch = mixed(agenda)
    chart = patch.exhibits[0].replacement
    chart.measures[0].label = 'Original measure'
    amended = revise_disclosures(data, parent, review, patch)
    assert amended['record']['review_scope']['restored_labels'] == {'1': 'Original measure'}
    patch.parent = amended['checksum']
    patch.additions.clear()
    patch.points.clear()
    review.findings = [review.findings[1]]
    patch.verdict = digest(review.model_dump())
    chart.measures[0].label = 'A new name'
    with pytest.raises(ValueError, match='restored source'):
        revise_disclosures(data, amended, review, patch)
    chart.measures[0].label = 'Original measure'
    chart.implication = 'Review the volatility before relying on this measure.'
    result = revise_disclosures(data, amended, review, patch)
    assert list(review_checklist(result['record'])) == ['D1', 'D2', 'R1', 'R2', 'R3']


def test_adjacent_series_requires_an_existing_balance_table():
    from adaptive_document_agent.agent.decision_findings import _balance_companions
    from tests.test_decision_balances import sources
    _, exhibit, rows = sources()
    original = exhibit.model_dump()
    added = exhibit.measures[-1].model_copy(update={'series': 6})
    exhibit.measures.append(added)
    s = rows[5]
    for o in s.observations:
        o.evidence[0].page = 3
    s.table.rows[s.observations[-1].row_id].page = 3
    assert _balance_companions(exhibit, rows, {3}, original) == {4, 6}
    assert not _balance_companions(exhibit, rows, {4}, original)
    assert not _balance_companions(exhibit, rows, {3}, {'measures': [{'series': 1}]})


def test_repair_cannot_introduce_an_unrequested_page(agenda):
    from types import SimpleNamespace
    data, parent, review, patch = mixed(agenda)
    data.document.pages.append(SimpleNamespace(page_number=2, text='Additional notes', tables=[]))
    patch.exhibits[0].replacement.context_pages.append(2)
    with pytest.raises(ValueError, match='outside the reviewed scope'):
        revise_disclosures(data, parent, review, patch)
