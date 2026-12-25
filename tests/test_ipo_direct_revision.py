"""Local contract checks for a direct revision. No model calls or document-specific fixtures."""
from copy import deepcopy
from types import SimpleNamespace as NS

from pydantic import ValidationError
import pytest

from adaptive_document_agent.models.decision import Exhibit
from adaptive_document_agent.services.decision_evidence import catalogue,check_plan
from adaptive_document_agent.services.decision_layout import editorial_fields,paired_row_style
from adaptive_document_agent.services.decision_review_view import native_tables
from tests.test_decision_edition import evidence,proposal
from tools.ipo_insight_v2.budget import BudgetStop,LUNA,TERRA,SOL
from tools.ipo_insight_v2.escalation import target_packet
from tools.ipo_insight_v2.live import ROUTES
from tools.ipo_insight_v2.qualifications import eligible_points
from tools.ipo_insight_v2.reader_copy import TextChange,copy_problem
from tools.ipo_insight_v2.thesis import receipt,verify_decision


def extended(n=12):
    return Exhibit(layout='paired_table',title='Costs rose',takeaway='Margins eased',
                   implication='Check the cost base.',context_pages=[],
                   measures=[dict(series=i+1,label=f'Expense {chr(65+i)}') for i in range(n)])


def test_matched_detail_table_reopens_with_all_rows_and_original_signs():
    row = catalogue(evidence())[1]
    table = extended()
    rows = {m.series:row for m in table.measures}
    assert paired_row_style(table)[0]>=11
    grid = native_tables([table],rows,False)[1]
    assert len(grid)==13 and len(grid[0])==4
    assert [r[0] for r in grid[1:]]==[m.label for m in table.measures]
    assert all(r[-2:]==['(110)','120'] for r in grid[1:])
    for n in [6,13]:
        with pytest.raises(ValidationError):
            extended(n)


def test_dense_layout_cannot_hide_extra_periods():
    draft = proposal()
    draft.pages.append(extended())
    data = evidence()
    candidate = NS(periods=('FY2019','FY2020','FY2021'))
    with pytest.raises(ValueError,match='two matched periods'):
        check_plan(data,draft,{i:candidate for i in range(1,13)},[1])


def test_stages_are_separate_and_specialist_checks_inherit_no_approval(monkeypatch):
    assert {k:ROUTES[k] for k in ('crosscheck','thesis','editor','review')}=={
        'crosscheck':TERRA,'thesis':SOL,'editor':LUNA,'review':LUNA}
    monkeypatch.setattr('tools.ipo_insight_v2.escalation.resolve_language',lambda _:NS(language='English'))
    data = evidence()
    data.document.pages.append(NS(page_number=2,text='Unrequested and unrelated'))
    item = NS(severity='major',physical_sources=[1],authored_pages=[1],problem='Basis?')
    review = NS(findings=[item,NS(severity='minor')])
    packet = target_packet(data,proposal(),review)
    assert list(packet['evidence'])==['p1'] and list(packet['issues'])==[1]
    assert 'Unrequested' not in str(packet)
    item.physical_sources=[3]
    with pytest.raises(ValueError,match="physical"):
        target_packet(data,proposal(),review)
    item.physical_sources=[1]
    data.document.pages[0].text="A"*33000
    with pytest.raises(ValueError,match='Narrow'):
        target_packet(data,proposal(),review)


@pytest.mark.parametrize('case',['duplicate','omitted','labels','unresolved'])
def test_investment_decision_cannot_silently_lose_original_rows(case):
    page = extended()
    answer = NS(table2=page,unresolved_material_errors=[])
    data = dict(tables={2:dict(existing=[1,2,4])})
    verify_decision(answer,data)
    if case=='duplicate': page.measures[1].series=1
    if case=='omitted': page.measures[0].series=13
    if case=='labels': page.measures[1].label=page.measures[0].label
    if case=='unresolved': answer.unresolved_material_errors=['Scope']
    with pytest.raises(ValueError):
        verify_decision(answer,data)


def test_wrong_specialist_folder_stops_before_reading_receipts(tmp_path):
    with pytest.raises(BudgetStop,match='specialist run'):
        receipt(tmp_path,'../outside','doc','thesis',SOL,None,pin='stale')


@pytest.mark.parametrize('body',['Use forty percent.', 'It is 百分之十.', 'Keep every required field.',
                                  'In 2021 years.', 'Use 55% of 100.2.'])
def test_unsupported_quantity_or_author_instructions_stop_publication(body):
    assert copy_problem(body)
    assert not copy_problem('Sales grew over the first five months of 2021.')


def test_wrong_script_separator_or_unbound_number_cannot_be_a_reader_point():
    args=dict(heading='Costs',additional_paragraphs=[])
    assert TextChange(**args,text='Costs reached [[p7q93]].')
    for body in ['Previous؛ next.', 'Asset 8.', 'Loss ([[p7q93]]).']:
        with pytest.raises(ValidationError):
            TextChange(**args,text=body)


def test_qualification_can_only_extend_an_actual_finding_and_direct_source():
    draft = proposal()
    finding = NS(authored_pages=[1],physical_sources=[5])
    record=dict(qualitative_bindings={'1.1':[dict(page=5,passage='p5b3',disclosure=1,quote='Limits')]},
                templates={},focus={'topics':[dict(disclosures=[1])]})
    assert list(eligible_points(draft,record,finding))==['point1_1_p5b3_t1']
    finding.physical_sources=[2]
    assert not eligible_points(draft,record,finding)
    finding.physical_sources=[5]
    finding.authored_pages=[2]
    assert not eligible_points(draft,record,finding)
