"""Reader checks on generic source series. No network or issuer-specific examples."""
from types import SimpleNamespace as NS
import re
from dataclasses import replace

from pptx.enum.chart import XL_CHART_TYPE
import pytest

from adaptive_document_agent.services.decision_assurance import common_qualifications
from adaptive_document_agent.services.decision_evidence import catalogue
from adaptive_document_agent.services.decision_render import _charts, verified_charts
from adaptive_document_agent.services.summary_visual_layout import display_segments, _reading_columns
from tests.test_body_data_index_v134 import roundtrip
from tests.test_decision_edition import evidence, proposal
from tests.test_presentation_brief import blank_deck
from tools.ipo_insight_v2.budget import BudgetStop,LUNA,SOL,TERRA
from tools.ipo_insight_v2.evaluation import compare_stories
from tools.ipo_insight_v2.publication import _financial_detail, _report_grid
from tools.ipo_insight_v2.reader_gate import by_model
from tools.ipo_insight_v2.refinement import preserve_references, protected_pattern, remove_unit_echoes
from tools.ipo_insight_v2.reader_copy import copy_problem
from tools.ipo_insight_v2.reconsider import retrieve,validate_support
from tools.ipo_insight_v2.resolution import AdditionalCondition


def test_only_an_exact_terminal_currency_and_unit_echo_is_removed():
    name = {"e1":"US$74.5 million"}
    assert remove_unit_echoes("Sales [[e1]] US$ million.",name)=="Sales [[e1]]."
    for text in ("Sales [[e1]] EUR million.", "Sales [[e1]] US$ thousand.",
                 "Sales [[e2]] US$ million.", "Sales [[e1]] US$ million per year."):
        assert remove_unit_echoes(text,name)==text
    assert copy_problem("Sales totaled US$74.5 million US$ million.")
    assert not copy_problem("Sales totaled US$74.5 million.")


def test_inline_years_preserve_every_existing_value_in_order():
    prior = "Rates went from [[rateA]] to [[rateB]]."
    revised = "Rates rose from [[rateA]] in [[yearA]] to [[rateB]] in [[yearB]]."
    issued = {"yearA":"2020","yearB":"2021"}
    pattern = protected_pattern(dict(template=prior,optional_date_ids=issued))
    assert re.fullmatch(pattern,revised)
    preserve_references(prior,revised,issued)
    for bad in (revised.replace("rateA","rateB"),revised.replace("yearA","cost"),
                revised.replace("[[rateB]]",""),revised.replace("yearB","rateA")):
        with pytest.raises(ValueError):
            preserve_references(prior,bad,issued)
        assert not re.fullmatch(pattern,bad)
    assert not re.fullmatch(pattern, revised.replace("[[yearA]]","2020"))


def test_period_footers_never_assume_unknowns_audited():
    rows = catalogue(evidence())
    panel = proposal().exhibits[0]
    for m in panel.measures:
        rows[m.series].observations[0].audited_status = "unaudited"
    assert common_qualifications(panel,rows,False)==["FY2022 (unaudited)"]
    assert common_qualifications(panel,rows,True)==["FY2022（未经审计）"]
    row = rows[panel.measures[0].series]
    row.observations[0].audited_status = "unknown"
    assert common_qualifications(panel,rows,False)==[]
    assert "FY2023" in "\n".join(_financial_detail(panel,rows,False))
    row.table.column_audit_statuses = ["unknown","audited","unknown"]
    with pytest.raises(ValueError,match="disagree"):
        common_qualifications(panel,rows,False)


def test_narrow_financial_charts_keep_full_dates_and_numbers_when_reopened():
    rows = catalogue(evidence())
    ex = proposal().exhibits[0]
    for m in ex.measures:
        s = rows[m.series]
        items = tuple(s.observations[-1].model_copy(update=dict(
            id=f"source{m.series}_{year}",period=f"{year}-11-30",value=(year+10)*1000000,
            raw_value=f"{(year+10)*1000:,}")) for year in range(2010,2016))
        rows[m.series] = replace(s,observations=items)
    deck = blank_deck()
    slide = deck.slides.add_slide(deck.slide_layouts[-1])
    _charts(slide,ex,rows,1.50,5.60)
    slide = roundtrip(deck).slides[-1]
    assert len(verified_charts(slide,ex,rows))==2
    chart = next(s.chart for s in slide.shapes if s.has_chart)
    assert chart.chart_type==XL_CHART_TYPE.BAR_CLUSTERED
    chart.plots[0].has_data_labels = False
    with pytest.raises(ValueError,match="Crowded"):
        verified_charts(slide,ex,rows)


def test_measured_columns_preserve_complete_paragraph_and_sentence_order():
    body = "A detailed review covers costs, order volumes and pricing in the current period. " * 12
    parts = display_segments(body)
    columns = _reading_columns(parts,11.30,4.15,15)
    assert len(columns)==2 and "".join("".join(c[2]) for c in columns)==body
    assert all(sum(c[3])<=4.15 for c in columns)
    assert _reading_columns(parts,11.30,.15,15) is None


def test_report_grid_does_not_change_sign_or_markdown_structure():
    cells = list(_report_grid([["Expense","FY"],["Fees | tax","(4,254)"]]))
    assert cells[2]==r"| Fees \| tax | \(4,254\) |"
    with pytest.raises(ValueError,match="rectangular"):
        list(_report_grid([["Amount","FY"],["Fees"]]))


def test_missing_or_changed_row_cannot_reach_the_readers():
    a = NS(series={"s1":{"values":["(14)"]}})
    for b in (NS(series={}),NS(series={"s1":{"values":["14"]}})):
        with pytest.raises(ValueError,match="dropped or changed"):
            compare_stories(None,a,b)


def test_unknown_usage_does_not_refund_a_request():
    def row(model, n, cost, state):
        return dict(model=model,state=state,requests=n,inputs=None,outputs=None,cached_input=None,
                    estimate_nusd=None,committed_nusd=cost)
    totals = dict(committed_usd=1.5,entries=[
        row(LUNA,9,800_000_000,"historical"),row(LUNA,1,200_000_000,"pending"),
        row(SOL,1,400_000_000,"settled"),row(TERRA,1,100_000_000,"settled")])
    result = by_model(totals)[LUNA]
    assert result["requests"]==10 and result["unsettled_requests"]==1
    assert result["committed_nusd"]==1_000_000_000
    with pytest.raises(BudgetStop):
        by_model(dict(totals,committed_usd=1.3))


def test_new_issue_search_is_local_and_returns_only_document_pages():
    pages = {n:f"The company operates products and equipment in area {n}." for n in range(1,30)}
    pages[17] = "The contract renewal assumptions rely on customer retention."
    pages[23] = "Actual contract renewal was lower than forecast."
    question = "How does actual contract renewal compare with retention assumptions?"
    topic,chosen = retrieve(pages,["Examine capital investment.",question],
                            "Missing contract renewal assumptions.")
    assert topic==question and {17,23}<=set(chosen)<=pages.keys() and len(chosen)<=5
    with pytest.raises(ValueError,match="identifiable"):
        retrieve(pages,["Pricing"],"Missing retention")


def test_unverified_or_repeated_specialist_paragraphs_never_count_as_support():
    packet = dict(evidence={"b":{"page":2,"quote":"Volume fell."}})
    answer = NS(support=["b"],directly_supported=True)
    assert validate_support(packet,answer)==packet["evidence"]
    for ids in (["b","b"],["x"]):
        with pytest.raises(ValueError):
            validate_support(packet,NS(support=ids,directly_supported=True))
    with pytest.raises(ValueError):
        validate_support(packet,NS(support=["b"],directly_supported=False))


def test_new_condition_requires_issued_tokens_and_specific_paragraphs():
    fields = dict(page=1,owner=1,disclosure="Renewal count",heading="Retention",passages=["b"])
    AdditionalCondition(text="Renewals fell to [[obs01]].",**fields)
    for bad in ("Renewals fell to 40.", "Verify [[obs01]."):
        with pytest.raises(ValueError):
            AdditionalCondition(text=bad,**fields)
    with pytest.raises(ValueError):
        AdditionalCondition(text="Check renewal terms.",**dict(fields,passages=[]))
