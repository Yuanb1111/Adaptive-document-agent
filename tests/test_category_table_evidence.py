"""Printed rows stay in the source packet, only genuine repeated passages need decisions."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent import retained_analysis
from adaptive_document_agent.agent.retained_category_scope import (
    CategoryBindingError, category_passages)
from adaptive_document_agent.models import DocumentPage
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_category_scope import COPY, NOTE, check, joint_draft, payload


def grid():
    text = 'USD’000    USD’000\nOutlays:\nLocal routes     –    (50)\nOther routes    14    23'
    body = [['Outlays:', '', ''], ['Local routes','–','(50)'],['Other routes','14','23']]
    table = ExtractedTable(page=1, table_id='first', source_layout_status='checked',
        column_types=['label','amount','amount'], default_raw_unit='USD’000',
        raw_header_lines=['USD’000 USD’000'], raw_body_lines=[' '.join(x.split()) for x in text.splitlines()[1:]],
        rows=[TableRow(cells=row,page=1,is_section_header=i==0) for i,row in enumerate(body)],
        raw_cells=body)
    doc = SimpleNamespace(pages=[DocumentPage(page_number=1, text=text, tables=[table])])
    context = dict(source_rows=[dict(id='item',table_id='first',categories={'route':'Local routes'},parent='Outlays')],
        source_pages=[dict(page=1,text=text)],
        observations=[dict(id='item', evidence=[dict(page=1,table_id='first')])],
        findings=[dict(selectable=True,insight=dict(id=k),observation_ids=['item']) for k in ['one','two']])
    return SimpleNamespace(document=doc), context


def test_exact_complete_grid_keeps_footnotes_and_all_underlying_sources():
    result, context = grid()
    context['source_pages'][0]['text'] += '\n\n'+NOTE
    result.document.pages[0].text = context['source_pages'][0]['text']
    before = deepcopy(context)
    assert len(category_passages(context)) == 2
    note, = category_passages(context, result=result)
    assert note['text'] == NOTE and note['insight_ids'] == ['one','two']
    assert context == before and result.document.pages[0].text == context['source_pages'][0]['text']


@pytest.mark.parametrize('defect', ['no_coords','copy','unit','scope','raw','extra','mixed','alignment','order','page','prose'])
def test_incomplete_or_mixed_block_still_needs_explicit_model_review(defect):
    result, context = grid()
    page = result.document.pages[0]
    table = page.tables[0]
    if defect == 'no_coords':
        table.source_layout_status = 'unchecked'
    if defect == 'copy':
        page.text += '\n\n' + page.text
    if defect == 'unit':
        table.default_raw_unit = 'USD'
    if defect == 'scope':
        context['source_rows'][0]['parent'] = 'Other group'
    if defect == 'raw':
        table.raw_cells[1][2] = '50'
    if defect == 'extra':
        page.text += '\n' + NOTE
    if defect == 'mixed':
        page.text = page.text.replace('Other routes','Only departures are included.\nOther routes')
    if defect == 'alignment':
        table.rows[1].alignment_status = 'ambiguous'
    if defect == 'order':
        table.raw_body_lines.reverse()
    if defect == 'page':
        table.page = 2
    if defect == 'prose':
        page.text = page.text.replace('14    23','not available')
        table.raw_body_lines[-1] = 'Other routes not available'
        table.rows[-1].cells = table.raw_cells[-1] = ['Other routes','not','available']
    context['source_pages'][0]['text'] = page.text
    assert category_passages(context, result=result)


def joint_request():
    result, _, draft = joint_draft()
    ids = draft.ordered_insight_ids
    wrong = dict(draft.model_dump(), category_checks=[check([ids[0],ids[1],'omitted']).model_dump()])
    correction = dict(withdraw_invalid_assignments=True, **{
        f'pair_{i}':dict(description=COPY,exclusion_reason=None) for i in range(1,len(ids)+1)})
    return result, ids, wrong, correction


def test_wrong_owner_gets_a_single_scoped_recheck_before_an_independent_review():
    result, ids, wrong, correction = joint_request()
    before = result.model_dump(include={'document','observations','insights'})
    mock = gateway([wrong, correction, dict(accepted=True, reason='Synthetic review of the bound pages.')])
    retained_analysis.select_retained_analysis(mock, result)
    assert [u['operation'] for u in mock.usage] == [
        'SourceAuthoredAnalysisSelection', 'CategoryAssignmentRepair', 'RetainedSelectionCoverage']
    packet = payload(mock.client.calls[1])
    assert set(packet['selected_pages']) == set(ids)
    assert {q['insight_id'] for q in packet['required_pairs'].values()} == set(ids)
    assert packet['category_passages'][0]['text'] == NOTE
    reviewed = payload(mock.client.calls[2])['proposed_selection']
    assert reviewed['ordered_insight_ids'] == ids
    for item in reviewed['decisions']:
        if item['decision'] == 'include':
            assert item['page']['source_context'][0]['description'] == COPY
    audit, = [json.loads(w.message) for w in result.validation_warnings
              if w.code=='retained_category_assignment_repair']
    assert audit['rejected_assignments']==wrong['category_checks'] and not audit['final_presentation_approval']
    assert before == result.model_dump(include=set(before))


@pytest.mark.parametrize('strict', [False, True])
def test_unresolved_owner_stays_rejected_and_strict_mode_does_not_retry(strict):
    result, _, wrong, correction = joint_request()
    correction['withdraw_invalid_assignments'] = False
    mock = gateway([wrong, correction])
    mock.settings.stop_on_first_error = strict
    with pytest.raises(CategoryBindingError, match='unrelated'):
        retained_analysis.select_retained_analysis(mock, result)
    assert len(mock.client.calls) == (1 if strict else 2)
    assert retained_analysis.selected_record(result) is None
