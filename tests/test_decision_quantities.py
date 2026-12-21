"""Unit and row provenance for numbers assembled from separate PDF cells."""
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.services.decision_evidence import check_plan, catalogue
from adaptive_document_agent.services.decision_quantities import quantity_sources, figure_tokens
from tests.test_decision_edition import evidence, proposal


def dated_debt():
    result = evidence()
    source = result.document.pages[0]
    source.text = 'October 31, 2024 June 30, 2024 (RMB in thousands) Total indebtedness 78,480 87,144'
    table = source.tables[0]
    table.unit_header = '(RMB in thousands)'
    table.column_scales = [None, 1000, 1000]
    table.column_currencies = [None, 'CNY', 'CNY']
    row = table.rows[0]
    row.cells[:3] = ['Total indebtedness', '78,480', '87,144']
    table.column_periods[1:3] = ['2024-06-30', '2024-10-31']
    for o in result.observations:
        o.period = table.column_periods[o.column_id]
        if o.column_id <= 2:
            o.as_of_date = o.period
            o.period_type = 'point_in_time'
    for j, o in enumerate(result.observations[:2],1):
        o.currency = 'RMB'
        o.raw_unit = 'RMB in thousands'
        o.metric_original = row.cells[0]
        o.raw_value = row.cells[j]
        o.value = int(o.raw_value.replace(',',''))*1000
        o.evidence[0].row_label = row.cells[0]
        o.evidence[0].text = o.raw_value
    draft = proposal()
    draft.exhibits[0].measures[0].series = 5
    point = draft.pages[0].points[0]
    point.context_pages = [1]
    point.text = 'October 31, 2024 indebtedness was RMB87,144 thousand.'
    return result, draft, point


def test_table_amount_retains_source_identity_and_ordered_comparison():
    result, draft, point = dated_debt()
    point.text = point.text.rstrip('.') + ' versus RMB78,480 thousand at June 30.'
    records = check_plan(result, draft, catalogue(result), [1])
    cells = records['1.1']['cells']
    assert [(c['period'], c['value']) for c in cells] == [('2024-10-31',87144000), ('2024-06-30',78480000)]
    assert cells[0]['unit']=='RMB in thousands' and cells[0]['metric']=='Total indebtedness'
    assert cells[0]['page']==1 and cells[0]['raw']=='87,144' and cells[0]['column']==2


@pytest.mark.parametrize('before,after', [
    ('RMB','HK$'), ('thousand','million'), (' thousand',''), ('indebtedness','cash'),
    ('87,144','87,145'), ('87,144','87,144.0'), ('RMB','-RMB'),
    ('October 31','June 30'), ('October 31, 2024','October 31'),
])
def test_wrong_narrative_claim_cannot_use_same_digits(before, after):
    result, draft, point = dated_debt()
    point.text = point.text.replace(before, after)
    with pytest.raises(ValueError,match='quantity'):
        check_plan(result, draft, catalogue(result), [1])


@pytest.mark.parametrize('tamper', ['header','scale','evidence_page','column_currency','cell','normalized','duplicate'])
def test_original_table_and_normalization_must_be_consistent(tamper):
    result, draft, _ = dated_debt()
    rows = catalogue(result)
    o = result.observations[1]
    table = result.document.pages[0].tables[0]
    if tamper=='header':
        table.unit_header = '(RMB in millions)'
    if tamper=='column_currency':
        table.column_currencies[2]='USD'
    if tamper=='scale':
        table.column_scales[2]=1
    if tamper=='evidence_page':
        o.evidence[0].page=5
    if tamper=='cell':
        table.rows[0].cells[2]='87,143'
    if tamper=='normalized':
        o.value=87144
    if tamper=='duplicate':
        result.observations.append(o.model_copy(update={'id':'ambiguous'}))
    with pytest.raises(ValueError,match='quantity'):
        check_plan(result, draft, rows, [1])


def test_scale_cannot_change_during_text_fitting_or_exact_matching():
    assert figure_tokens('RMB3.2 million,') != figure_tokens('RMB3.2 thousand')
    assert figure_tokens('2024, sales') == figure_tokens('sales in 2024')
    with pytest.raises(ValueError,match='absent'):
        quantity_sources('RMB3.2 million', [1], {1:'RMB3.2 thousand'})


def test_percent_header_cannot_be_borrowed_by_adjacent_volume_column():
    def line(x, y, text):
        return dict(text=text, bbox=[x,y,x+10,y+6])
    page=NS(page_number=5, text_blocks=[dict(lines=[line(70,12,'2023'),line(100,5,'Share'),line(100,12,'(%)')]),
                                       dict(lines=[line(10,50,'Item A'),line(70,50,'8.9'),line(100,50,'13.0')])])
    source={5:'Share 2023 2022 (%) Item A 8.9 13.0'}
    proofs = []
    assert quantity_sources('Share in 2023 was 13.0%', [5], source, originals={5:page}, proofs=proofs)=={5}
    assert proofs[0]['row_label']=='Item A' and proofs[0]['period']=='2023'
    for text in ('Share in 2023 was 8.9%', 'Share in 2022 was 13.0%', 'Costs in 2023 were 13.0%'):
        with pytest.raises(ValueError,match='absent'):
            quantity_sources(text, [5], source, originals={5:page})
