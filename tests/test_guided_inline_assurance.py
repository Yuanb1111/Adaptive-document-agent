"""A qualifier inside an ordered sentence belongs only to its exact printed amount."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.assurance import check_assurance
from adaptive_document_agent.agent.guided.reading import Reading, check_literals


SOURCE = ("For the years ended September 30, 2021 and 2022 and the six months ended 31 March 2022 and 2023, "
          "cash received from retail customers amounted to USD24,100, USD27,030, USD10,500\n"
          "(unaudited) and USD12,600, respectively.")
CLAIM = "截至2022年3月31日及2023年3月31日止六个月，零售回款依次为USD10,500（未经审计）及USD12,600"


def verify(copy=CLAIM, source=SOURCE, other=None, unaligned=False):
    pages = [SimpleNamespace(page_number=2, text=source)]
    refs = ["P2.1"]
    if other:
        pages.append(SimpleNamespace(page_number=4, text=other))
        refs.append("P4.1")
    reading = Reading(SimpleNamespace(pages=pages, outline=[]), [p.page_number for p in pages])
    if unaligned:
        reading.unaligned.add(2)
    point = SimpleNamespace(label="回款", text=copy+"。", references=refs)
    check_assurance(SimpleNamespace(rows=[1], headline="客户付款增加", points=[point]), reading)
    check_literals(copy, reading.resolve(refs))


def test_inline_status_is_separate_from_the_exhibit_and_limited_to_one_complete_period_group():
    verify()
    verify("截至2017年8月31日、2018年8月31日及2019年8月31日止年度，运费分别为HK$18、HK$42及HK$56（已审计）",
           "During the years ended 31 August 2017, 2018 and 2019, freight charges were "
           "HK$18, HK$42 and HK$56 (audited), respectively.")
    verify("截至2020年12月31日及2021年12月31日止三个月，租金依次为GBP12.50及GBP21.40（未经审计）",
           "In the three months ended December 31, 2020 and 2021, rentals were "
           "GBP12.50 and GBP21.40 (unaudited) respectively.")


@pytest.mark.parametrize("before,after", [
    ("2022年3月31日及2023年3月31日", "2023年3月31日及2022年3月31日"),
    ("2022年3月31日", "2021年9月30日"), ("3月31日", "3月30日"), ("止六个月", "止年度"),
    ("止六个月", "止九个月"), ("零售回款", "两期均为零售回款"),
    ("未经审计", "已审计"), ("未经审计", "未经审核"),
    ("（未经审计）及USD12,600", "及USD12,600（未经审计）"),
    ("USD10,500", "USD10,500千元"), ("USD10,500", "USD10500"), ("USD10,500", "USD10.5"),
    ("USD10,500", "-USD10,500"), ("USD12,600", "HK$12,600"), ("USD12,600", "USD24,100"),
    ("及USD12,600", ""), ("USD12,600", "USD12,600及USD27,030"),
    ("USD10,500（未经审计）及USD12,600", "USD12,600及USD10,500（未经审计）"),
])
def test_wrong_period_scope_amount_currency_or_marker_cannot_be_repaired_by_other_digits(before, after):
    with pytest.raises(ValueError, match="audit status"):
        verify(CLAIM.replace(before, after))


@pytest.mark.parametrize("before,after", [
    ("(unaudited)", ""), ("(unaudited)", "(audited)"), ("USD27,030", "USD27,030 (audited)"),
    ("USD12,600", "USD10,500"), ("USD27,030, ", ""), ("respectively", "in aggregate"),
    ("2022 and 2023", "2022"), ("2022 and 2023", "2023 and 2022"), ("six months", "two months"),
    ("USD10,500", "GBP10,500"), ("USD10,500", "-USD10,500"), ("31 March", "31 February"),
    ("USD10,500\n(unaudited)", "USD10,500.\n(unaudited)"), ("retail", "retail 6"),
])
def test_no_implicit_period_or_status_and_no_assembly_across_sources(before, after):
    with pytest.raises(ValueError, match="audit status"):
        verify(source=SOURCE.replace(before, after), other="The separate schedule was unaudited.")


def test_inline_marker_needs_a_unique_occurrence_from_an_unambiguous_page():
    with pytest.raises(ValueError, match="audit status"):
        verify(other=SOURCE)
    with pytest.raises(ValueError, match="audit status"):
        verify(other="The rate schedule includes USD10,500 (audited) in another category.")
    with pytest.raises(ValueError, match="audit status"):
        verify(unaligned=True)
