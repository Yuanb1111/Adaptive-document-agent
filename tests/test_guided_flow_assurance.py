"""A separate cash-flow or expense schedule must prove its own audit marker."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.assurance import check_assurance
from adaptive_document_agent.agent.guided.reading import Reading, check_literals


WHEN = "截至2017年及2018年9月30日止两个年度，以及截至2018年及2019年3月31日止六个月"
AMOUNTS = "81千美元、97千美元、31千美元（未经审计）及52千美元"
CLAIM = "运费，" + WHEN + "，依次为" + AMOUNTS


def schedule(n=8):
    years = ["2017", "2018", "2018", "2019"]
    header = ["Years ended Six months ended", "30 September 31 March", " ".join(years),
              "USD’000 USD’000 USD’000 USD’000", "(Unaudited)"]
    values = ["Freight", "81", "97", "31", "52"]
    original = "\n".join([*header, " ".join(values)])
    row = SimpleNamespace(cells=values, page=n, column_periods=[None]*5, alignment_status="resolved")
    table = SimpleNamespace(page=n, table_id="expenses", raw_header_lines=header,
                            column_periods=[None, "FY2017", "FY2018", "6M2018", "6M2019"],
                            column_audit_statuses=["unknown"]*3+["unaudited", "unknown"],
                            column_types=["label"]+["amount"]*4, column_currencies=[None]+["USD"]*4,
                            column_scales=[None]+[1000]*4, default_currency="USD",
                            default_unit_scale=1000, default_raw_unit="USD’000", rows=[row])
    lines = [dict(bbox=[100*i, 60, 100*i+32, 70], text=y) for i, y in enumerate(years)]
    lines.append(dict(bbox=[188, 80, 244, 90], text="(Unaudited)"))
    return SimpleNamespace(page_number=n, text=original, tables=[table], text_blocks=[dict(lines=lines)])


def verify(copy=CLAIM, pages=None, excluded=False, refs=None):
    pages = pages or [schedule()]
    reading = Reading(SimpleNamespace(pages=pages, outline=[]), [p.page_number for p in pages])
    if excluded:
        reading.unaligned.add(8)
    refs = refs or list(reading.passages)
    point = SimpleNamespace(text="本期运输支出增加。\n" + copy + "。", label="费用", references=refs)
    check_assurance(SimpleNamespace(rows=[object()], headline="运输支出上升", points=[point]), reading)
    check_literals(copy, reading.resolve(refs), column_dates=reading.column_dates(refs))


SECOND = "仓储费依次为28千美元、29千美元、(13)千美元（未经审计）及16千美元"


def with_note_column():
    page = schedule()
    table, = page.tables
    table.column_types.insert(1, "reference")
    table.column_periods.insert(1, None)
    table.column_currencies.insert(1, None)
    table.column_scales.insert(1, None)
    table.column_audit_statuses.insert(1, "unknown")
    table.raw_header_lines[2] = "Note " + table.raw_header_lines[2]
    table.rows[0].cells.insert(1, "8(b)")
    table.rows.append(SimpleNamespace(
        cells=["Storage", "16", "28", "29", "(13)", "16"], column_periods=[None]*6,
        page=page.page_number, alignment_status="resolved"))
    page.text = "\n".join([*table.raw_header_lines, *(" ".join(r.cells) for r in table.rows)])
    return page


def test_a_shared_date_axis_requires_the_same_printed_columns_and_full_cited_rows():
    verify(CLAIM + "；" + SECOND, [with_note_column()])
    first = "截至2018年及2019年3月31日止六个月，运费分别为31千美元（未经审计）及52千美元"
    same = "仓储费依次为(13)千美元（未经审计）及16千美元"
    verify(first + "；" + same, [with_note_column()])
    for invalid in (first+"；"+SECOND, CLAIM+"；"+same, CLAIM+"。"+SECOND, CLAIM+"\n"+SECOND,
                    CLAIM+"；"+SECOND.replace("(13)", "13"), CLAIM+"；"+SECOND.replace("28", "16"),
                    CLAIM+"；"+SECOND.replace("28", "8"), CLAIM+"；"+SECOND.replace("(13)", "31"),
                    CLAIM+"；"+SECOND.replace("16千美元", "16美元"), CLAIM+"；"+SECOND+"；"+SECOND):
        with pytest.raises(ValueError, match="audit status"):
            verify(invalid, [with_note_column()])
    page = with_note_column()
    page.tables[0].column_types[1] = "amount"
    with pytest.raises(ValueError, match="audit status"):
        verify(CLAIM, [page])
    page = with_note_column()
    page.text = page.text.replace("8(b)", "7(d)")
    with pytest.raises(ValueError, match="audit status"):
        verify(CLAIM, [page])


def test_marker_attached_to_a_complete_date_and_duration_still_requires_exact_signed_values():
    when = "截至2018年3月31日止六个月（未经审计）及截至2019年3月31日止六个月"
    wording = when + "，仓储费分别为（13）千美元及16千美元"
    verify(wording, [with_note_column()])
    compact = when + "，运费依次为31及52千美元，仓储费依次为(13)及16千美元"
    verify(compact, [with_note_column()])
    for bad in (compact.replace("31及52", "52及31"), compact.replace("(13)", "13"),
                compact.replace("52千美元", "52"), compact.replace("16千美元", "16美元"),
                compact.replace("(13)及16", "31及52")):
        with pytest.raises(ValueError, match="audit status"):
            verify(bad, [with_note_column()])
    verify("截至2017年及2018年9月30日止两个年度，以及" + when +
           "，仓储费依次为28千美元、29千美元、(13)千美元及16千美元", [with_note_column()])
    for wrong in (wording.replace("（13）", "13"), wording.replace("（13）", "16"),
                  wording.replace("2018年", "2017年"), wording.replace("六个月", "三个月", 1),
                  wording.replace("（未经审计）", "").replace("，仓储费", "（未经审计），仓储费")):
        with pytest.raises(ValueError, match="audit status"):
            verify(wrong, [with_note_column()])


def test_a_semicolon_cannot_transfer_dates_between_disconnected_tables():
    left = with_note_column()
    right = with_note_column()
    left.tables[0].rows.pop()
    left.text = left.text.rsplit("\n", 1)[0]
    right.page_number = right.tables[0].page = 10
    right.tables[0].rows.pop(0)
    right.tables[0].rows[0].page = 10
    right.text = "\n".join(s for s in right.text.splitlines() if "Freight" not in s)
    verify(CLAIM, [left, right])
    with pytest.raises(ValueError, match="audit status"):
        verify(CLAIM + "；" + SECOND, [left, right])


def test_full_row_proves_only_the_physically_marked_amount():
    verify()
    verify("截至2017年9月30日及2018年9月30日止年度，"
           "截至2018年3月31日及2019年3月31日止六个月，运费分别为" + AMOUNTS)


@pytest.mark.parametrize("before,after", [
    ("2017年", "2018年"), ("2017年及", ""), ("3月31日", "3月30日"),
    ("六个月", "九个月"), ("两个年度", "三个年度"), ("运费", "各期运费均"),
    ("31千美元（未经审计）及52千美元", "31千美元及52千美元（未经审计）"),
    ("未经审计", "已审计"), ("未经审计", "未经审阅"), ("97千美元、", ""),
    ("31千美元", "31美元"), ("31千美元", "31千港元"), ("31千美元", "-31千美元"),
    ("31千美元", "31.0千美元"), ("81千美元、97千美元", "97千美元、81千美元"),
])
def test_swapped_period_duration_unit_amount_or_flag_is_not_a_match(before, after):
    with pytest.raises(ValueError, match="audit status"):
        verify(CLAIM.replace(before, after))


def test_two_owners_excluded_page_and_missing_or_shifted_anchors_never_authorize_an_audit_claim():
    with pytest.raises(ValueError, match="audit status"):
        verify(pages=[schedule(), schedule(9)])
    with pytest.raises(ValueError, match="audit status"):
        verify(excluded=True)
    for fault in ("shift", "unresolved", "no marker", "raw row", "other scale", "partial citation"):
        page = schedule()
        refs = None
        if fault == "shift":
            page.text_blocks[0]["lines"][-1]["bbox"] = [90, 80, 142, 90]
        if fault == "unresolved":
            page.tables[0].rows[0].alignment_status = "unresolved"
        if fault == "no marker":
            page.text = page.text.replace("(Unaudited)", "")
        if fault == "raw row":
            page.text = page.text.replace("81 97", "97 81")
        if fault == "other scale":
            page.tables[0].column_scales[3] = 1
        if fault == "partial citation":
            page.text = page.text.replace("\nFreight", "\n"+" "*920+"\nFreight")
            refs = ["P8.1"]
        with pytest.raises(ValueError, match="audit status"):
            verify(pages=[page], refs=refs)
