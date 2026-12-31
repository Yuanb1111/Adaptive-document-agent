"""One physical snapshot, date, value and assurance per qualified balance."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.assurance import check_assurance
from adaptive_document_agent.agent.guided.reading import Reading, check_literals
from adaptive_document_agent.agent.guided.writer import check_page
from adaptive_document_agent.models.outline import PageDraft, Section
from adaptive_document_agent.services.calendar_claims import UnsupportedCalendarLabel


def test_grouped_years_keep_printed_endpoint_and_do_not_borrow_dates_or_individual_years():
    pages = [
        SimpleNamespace(page_number=6, text="For each of the two fiscal years ended 31 March 2018, "
                        "deliveries were 82 and 97 units, respectively."),
        SimpleNamespace(page_number=7, text="The limits for each of the three years ending "
                        "September 30, 2024 are 150, 170 and 185 units respectively."),
        SimpleNamespace(page_number=8, text="The inspection took place on March 31, 2017.")]
    reading = Reading(SimpleNamespace(pages=pages, outline=[]), [6, 7, 8])
    section = Section(key="deliveries", title="交付与限额", visual="text", kind="evidence",
                      question="实际交付和后续限额分别适用于哪些期间？",
                      primary="交付记录", check="合同与各期上限")
    draft = PageDraft(key=section.key, headline="交付量增加，后续仍受上限约束", rows=[], display="text",
                      evidence_note="实际交付与限额分列。", points=[
                          dict(label="交付", text="截至2018年3月31日的两个财年，交付量依次为82、97台。",
                               kind="fact", references=["P6.1"]),
                          dict(label="限额", text="截至2024年9月30日的三个年度，交付上限依次为150、170、185台。",
                               kind="fact", references=["P7.1"])])
    check_page(section, draft, reading, {}, set(reading.pages))
    for year in ("2017年3月31日", "2017年3月", "2017年"):
        changed = draft.model_copy(deep=True)
        changed.points[0].text = f"截至{year}及2018年3月31日的财年，交付量依次为82、97台。"
        with pytest.raises(ValueError, match="remove inferred years") as failure:
            check_page(section, changed, reading, {}, set(reading.pages))
        message = str(failure.value)
        assert "repeat the FULL year" not in message
        assert "2017-03" not in message and "2024-09" not in message
        if "月" in year:
            assert "2018-03" in message
    with pytest.raises(UnsupportedCalendarLabel) as failure:
        check_literals("截至2022年9月30日止年度", reading.resolve(["P7.1"]))
    assert failure.value.available == ("2024-09-30",)
    with pytest.raises(ValueError, match="1850"):
        check_literals("截至2024年9月30日的三个年度，交付上限依次为150、170、1850台。", reading.resolve(["P7.1"]))


def snapshot():
    heading = ["As of March 31, As of August 31, As of September 30,", "2020 2021 2022"]
    body = ["(USD thousands)", "(unaudited)", "Deposits 11,006 22,007 33,008 44,009"]
    table = SimpleNamespace(page=8, table_id="deposits", raw_header_lines=heading + body[:2],
                            column_periods=[None, "2020-03-31", "2021-03-31", "2022-08-31", "2022-09-30"],
                            column_audit_statuses=["unknown"] * 4 + ["unaudited"],
                            rows=[SimpleNamespace(alignment_status="resolved", cells=body[-1].split())])
    page = SimpleNamespace(page_number=8, text="\n".join(heading + body), tables=[table])
    return Reading(SimpleNamespace(pages=[page], outline=[]), [8])


def test_abbreviated_month_ends_require_an_unambiguous_last_day_without_borrowing_a_year():
    reader = snapshot()
    refs = ["P8.1"]
    for wording in ["9月末", "2022年9月底", "2022年8月末", "9月30日", "2022年9月30日"]:
        check_literals(wording, reader.resolve(refs), column_dates=reader.column_dates(refs))
    for wording in ["2020年9月30日", "2020年9月底", "3月底", "9月末共9个客户", "2022年9月31日"]:
        with pytest.raises(ValueError):
            check_literals(wording, reader.resolve(refs), column_dates=reader.column_dates(refs))
    february = [SimpleNamespace(text="Results as of February 28, 2024.")]
    with pytest.raises(ValueError):
        check_literals("2024年2月末", february)
    check_literals("2024年2月末", [SimpleNamespace(text="Results as of February 29, 2024.")])


def test_date_and_immediately_adjacent_amount_are_verified_separately_across_two_years():
    cited = [SimpleNamespace(text="September 30, 2020 and September 30, 2021. Balances 11,450 and 12,730.")]
    check_literals("存款由2020年9月30日11,450升至2021年9月30日12,730。", cited)
    for wrong in ["2021年9月30日11,451", "2022年9月30日12,730", "2021年9月29日12,730",
                  "2021年9月30日30", "存款9月末12,730", "2020年9月30日11,450与2021年9月末12,731"]:
        with pytest.raises(ValueError):
            check_literals(wrong, cited)


def test_status_must_be_scoped_to_the_printed_month_and_its_own_amount():
    reading = snapshot()
    point = SimpleNamespace(label="存款", references=["P8.1"], text="")
    page = SimpleNamespace(rows=[object()], headline="存款发生变动", points=[point])
    point.text = "2022年9月末存款44,009千美元，未经审计。"
    check_assurance(page, reading)
    for wording in ["2022年8月底未经审计的存款为33,008千美元。", "2022年9月末存款33,008千美元，未经审计。",
                    "2022年9月末存款44,009千美元，已经审计。", "未经审计的存款为44,009千美元。",
                    "2022年9月底存款已审计，2022年8月底存款33,008千美元。"]:
        point.text = wording
        with pytest.raises(ValueError):
            check_assurance(page, reading)
    point.references = []
    with pytest.raises(ValueError):
        check_assurance(page, reading)


def test_shorthand_month_needs_a_unique_cited_month_year_and_keeps_ordinary_quantities():
    cited = [SimpleNamespace(text="In May 2023 we filed. Accepted in June 2023. Forecast for 2024.")]
    for text in ["2023年5月申报，6月获受理。", "2023年5月提交，6月受理，预计2024年获批。", "于6月份受理。"]:
        check_literals(text, cited)
    for text in ["2024年5月提交，6月受理。", "2024年内申请于6月受理。", "2023年5月申请，7月受理。",
                 "6月底获批。", "2023年5月申报，6月受理，共6个项目。", "审批用时6个月。"]:
        with pytest.raises(ValueError):
            check_literals(text, cited)
    more = [*cited, SimpleNamespace(text="The next round in June 2024 has 6 participants.")]
    with pytest.raises(ValueError):
        check_literals("于6月受理。", more)
    check_literals("于2023年6月受理。", more)
    check_literals("2024年6月共6名。", more)


def test_dated_balance_comparison_requires_one_row_two_columns_and_a_local_qualifier():
    reader = snapshot()
    point = SimpleNamespace(label="余额", references=["P8.1"], text="")
    page = SimpleNamespace(rows=[object()], headline="存款变化", points=[point])
    for wording in ["2022年9月30日未经审计存款44,009千美元，高于2022年8月31日的33,008千美元。",
                    "存款由2022年8月31日33,008升至9月30日未经审计44,009千美元。",
                    "存款从2022年8月底33,008升至2022年9月末44,009千美元（未经审计）。"]:
        point.text = wording
        check_assurance(page, reader)
    for wording in ["2022年9月末未经审计存款33,008，高于2022年8月末的44,009。",
                    "2022年9月末存款44,009，高于2022年8月末未经审计的33,008。",
                    "2022年9月末及2022年8月末存款均未经审计，分别为44,009及33,008。",
                    "2022年9月末未经审计存款44,009，高于2022年8月末的11,006。",
                    "2022年9月末未经审计存款44,009，高于2022年8月末的存款。",
                    "未经审计的2022年9月末存款44,009，高于2022年8月末的33,008。",
                    "2022年9月末未经审阅存款44,009，高于2022年8月末的33,008。",
                    "2022年9月末未经审计存款44,009，高于2020年8月末的33,008。"]:
        point.text = wording
        with pytest.raises(ValueError):
            check_assurance(page, reader)
    point.text = "2022年9月末未经审计存款44,009，高于2022年8月末的33,008。"
    table = reader.pages[8].tables[0]
    table.rows[0].cells[3] = "33,009"
    table.rows.append(SimpleNamespace(cells=["Other", "1", "2", "33,008", "55,555"]))
    with pytest.raises(ValueError):
        check_assurance(page, reader)


LISTED = ("存款（千美元）截至2020年3月31日、2021年3月31日、2022年8月31日及2022年9月30日（未经审计）"
          "依次为11,006、22,007、33,008、44,009。")


def check_listed(reader, text=LISTED, refs=("P8.1",)):
    point = SimpleNamespace(label="余额", references=list(refs), text=text)
    check_assurance(SimpleNamespace(rows=[object()], headline="存款变化", points=[point]), reader)


def test_qualified_parallel_lists_bind_each_full_date_to_its_exact_printed_cell():
    from adaptive_document_agent.services.guided_typography import point_copy

    reader = snapshot()
    check_listed(reader)
    printed = point_copy(LISTED, True, width=5.86)
    assert printed.replace("\v", "") == LISTED and "2022年9月30日（未经审计）" in printed
    check_listed(reader, LISTED.replace("依次为", "分别为"))
    check_listed(reader, LISTED.replace("（未经审计）", "(未经审计)"))
    with pytest.raises(ValueError):
        check_listed(reader, refs=())
    reader.unaligned.add(8)
    with pytest.raises(ValueError):
        check_listed(reader)


@pytest.mark.parametrize("old,new", [
    ("2022年8月31日及2022年9月30日（未经审计）", "2022年8月31日（未经审计）及2022年9月30日"),
    ("2022年9月30日", "9月30日"), ("2022年8月31日", "2022年9月30日"),
    ("2020年3月31日、2021年3月31日", "2021年3月31日、2020年3月31日"),
    ("依次为", "合计为"), ("（未经审计）", "均未经审计"), ("未经审计", "已经审计"),
    ("33,008、44,009", "44,009、33,008"), ("11,006、", ""), ("22,007", "(22,007)"),
    ("44,009", "44,009.0"), ("33,008", "33008"), ("44,009", "44,009、55,010"),
])
def test_ambiguous_or_misaligned_dates_values_and_assurance_still_block(old, new):
    with pytest.raises(ValueError):
        check_listed(snapshot(), LISTED.replace(old, new))


@pytest.mark.parametrize("damage", ["ambiguous", "unquoted", "duplicated", "period", "flag", "cells"])
def test_parallel_balances_need_one_cited_intact_row_in_printed_column_order(damage):
    reader = snapshot()
    table = reader.pages[8].tables[0]
    row = table.rows[0]
    if damage == "ambiguous":
        row.alignment_status = "ambiguous"
    elif damage == "unquoted":
        row.cells[0] = "Not present"
    elif damage == "duplicated":
        table.rows.append(row)
    elif damage == "period":
        row.column_periods = table.column_periods
    elif damage == "flag":
        table.column_audit_statuses[4] = "unknown"
    else:
        row.cells[2] = "999,999"
    with pytest.raises(ValueError):
        check_listed(reader)
