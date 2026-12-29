"""Physical column dates only. Vary dates, document order, assurance and citation windows."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.period_headers import _bind
from adaptive_document_agent.agent.guided.reading import Reading, check_literals
from adaptive_document_agent.agent.guided.rows import period_label
from adaptive_document_agent.extraction.borderless_layout import SourceLine, geometric_audit_statuses


@pytest.mark.parametrize("heading,first,second", [
    ("For the years ended For the six months ended March 31, September 30,", "03-31", "09-30"),
    ("Years ended Six months 30 June ended 31 December", "06-30", "12-31"),
    ("For the year ended For the six months December 31, ended June 30,", "12-31", "06-30"),
])
def test_annual_and_interim_numbers_remain_distinct_in_stacked_headers(heading, first, second):
    group = _bind(["FY2018", "FY2019", "6M2019", "6M2020"], "Notes 2018 2019 2019 2020", heading)
    assert group["FY2019"] == f"2019-{first}" and group["6M2019"] == f"2019-{second}"
    assert group["6M2020"] == f"2020-{second}"
    assert period_label(SimpleNamespace(period="6M2019"), group["6M2019"]) == (
        "2019年上半年" if second == "06-30" else "2019年中期")


@pytest.mark.parametrize("dates,years", [
    ("For the years ended 31 December and six months ended 30 June", "2018 2019 2020 2019"),
    ("For the years ended 31 December and nine months ended 30 June", "2018 2019 2019 2020"),
    ("For the years ended and six months ended 30 June", "2018 2019 2019 2020"),
    ("For the years ended 31 December and six months ended 31 February", "2018 2019 2019 2020"),
    ("For the six months ended 30 June and years ended 31 December", "2018 2019 2019 2020"),
    ("The statement is dated 31 December 2017 and covers 30 June", "2018 2019 2019 2020"),
])
def test_incomplete_or_reordered_header_does_not_license_a_date(dates, years):
    assert not _bind(["FY2018", "FY2019", "6M2019", "6M2020"], years, dates)


def test_period_split_across_fragments_requires_both_original_fragments():
    lines = ["For the year ended For the six months ended", "31 March 30 September", "2019 2020 2020 2021"]
    table = SimpleNamespace(table_id="fees", page=8, raw_header_lines=lines,
         column_periods=[None,"FY2019","FY2019","FY2020","FY2020","6M2020","6M2020","6M2021","6M2021"],
         rows=[SimpleNamespace(alignment_status="resolved")])
    page = SimpleNamespace(page_number=8, text="x" * 842 + "\n" + "\n".join(lines) + "\nFees 600",
                           tables=[table])
    reader = Reading(SimpleNamespace(pages=[page], outline=[]), [8])
    h = reader.headers[8, "fees"]
    assert len(h.refs) == 2
    copy = "截至2020年9月30日的六个月费用为600"
    refs = ["P8.1", "P8.2"]
    check_literals(copy, reader.resolve(refs), column_dates=reader.column_dates(refs))
    for local in (refs[:1], refs[1:]):
        with pytest.raises(ValueError):
            check_literals(copy, reader.resolve(local), column_dates=reader.column_dates(local))
    with pytest.raises(ValueError):
        check_literals(copy.replace("9月", "6月"), reader.resolve(refs), column_dates=reader.column_dates(refs))
    table.rows[0].alignment_status = "ambiguous"
    assert not Reading(SimpleNamespace(pages=[page], outline=[]), [8]).headers


def test_shared_year_keeps_unmarked_snapshot_columns_unknown():
    periods = ["2018-09-30", "2019-09-30", "2020-03-31", "2020-04-30"]
    scope = "As of September 30, As of March 31, As of April 30,"
    assert _bind(periods, "2018 2019 2020", scope) == {p:p for p in periods}
    assert not _bind(periods, "2018 2019 2020", scope.replace("March", "May"))
    years = SourceLine("2018 2019 2020", [(0, 4, 90, 110), (5, 9, 190, 210), (10, 14, 340, 360)])
    anchors = ([110, 210, 310, 410], [100, 200, 300, 400], 100)
    marker = SourceLine("(unaudited)", [(0, 11, 380, 420)])
    bare = ["unknown"] * 4
    assert geometric_audit_statuses([marker], years, 4) == bare
    assert geometric_audit_statuses([marker], years, 4, crossed_anchors=anchors) == [*bare[:3],"unaudited"]
    for uncertain in [SourceLine("(unaudited)", [(0, 11, 330, 370)]),
                      SourceLine("(unaudited)", [(0, 11, 335, 460)]), SourceLine("(unaudited)")]:
        assert geometric_audit_statuses([uncertain], years, 4, crossed_anchors=anchors) == bare
    opposite = SourceLine("(audited)", [(0, 9, 385, 415)])
    assert geometric_audit_statuses([marker, opposite], years, 4, crossed_anchors=anchors) == bare


def test_repeated_dates_resolve_only_from_a_unique_adjacent_source_anchor():
    from adaptive_document_agent.agent.guided.period_headers import header_trace
    lines = ["Years ended Six months", "31 December ended 30 June", "2018 2019 2019 2020", "USD millions"]
    captions = ["6 Other revenues", "Income for the year/period", ""]
    amounts = ["Subscriptions 10 12 9 8", "Services 31 32 19 18", "Exports 5 4 2 3"]
    page = SimpleNamespace(page_number=9, text="", tables=[])
    for i, (caption, amounts_row) in enumerate(zip(captions, amounts)):
        page.text += "\n".join((caption, *lines, amounts_row)) + "\n"
        page.tables.append(SimpleNamespace(table_id=f"T{i}", page=9, raw_body_lines=[amounts_row],
            raw_header_lines=([caption] if caption else []) + lines,
            column_periods=[None, "FY2018", "FY2019", "6M2019", "6M2020"],
            rows=[SimpleNamespace(alignment_status="resolved")]))
    reader = Reading(SimpleNamespace(pages=[page], outline=[]), [9])
    assert len(reader.headers) == 3
    for i, amounts_row in enumerate(amounts):
        row = SimpleNamespace(page=9, source=f"T{i}", cells=[SimpleNamespace(period="6M2019")])
        item = header_trace(reader, row)
        assert item["period_ends"] == ["2019-06-30"]
        assert item["printed_header"] == "\n".join(lines[:3])
        assert page.text[item["header_span"][1]:].startswith("\nUSD millions\n" + amounts_row)
    # The final table lacks a unique caption. A second copy of its data makes
    # it unsafe to bind even though all four dates coincide.
    page.text += "\n".join((*lines, amounts[-1])) + "\n"
    reader = Reading(SimpleNamespace(pages=[page], outline=[]), [9])
    assert len(reader.headers) == 2 and header_trace(reader, row) == {}


def test_literal_duration_codes_bind_the_printed_header_without_assuming_an_end_date():
    from adaptive_document_agent.agent.guided.period_headers import header_trace

    periods = ["FY2018", "FY2019", "6M2019", "6M2020"]
    line = "   ".join(periods)
    table = SimpleNamespace(table_id="x", page=1, raw_header_lines=[line],
        column_periods=[None, *periods], rows=[SimpleNamespace(alignment_status="resolved")])
    page = SimpleNamespace(page_number=1, text="Results\n" + line + "\nCosts 120 130 60 50", tables=[table])
    reader = Reading(SimpleNamespace(pages=[page], outline=[]), [1])
    row = SimpleNamespace(page=1, source="x", cells=[SimpleNamespace(period="6M2019")])
    trace = header_trace(reader, row)
    assert trace["printed_header"] == line and "period_ends" not in trace
    assert not reader.column_dates(trace["header_references"])
    with pytest.raises(ValueError, match="complete date"):
        check_literals("截至2019年6月30日", reader.resolve(trace["header_references"]))
    table.column_periods[-1] = "FY2020"
    assert not Reading(SimpleNamespace(pages=[page], outline=[]), [1]).headers


@pytest.mark.parametrize("defect", ["", "absent", "wrong_owner", "year", "offset", "date", "ambiguous"])
def test_staggered_heading_uses_physical_columns_and_original_text_together(defect):
    # The interim label appears first in text order but over the last year in the PDF.
    def box(x, y, text):
        return dict(text=text, bbox=[x-12, y, x+12, y+8])

    raw = ["Fivemonthsended", "Years ended 31March 31August", "2018 2019 2020"]
    original = "Five months ended\n  Years ended 31 March      31 August\n  2018   2019    2020"
    lines = [box(260, 10, "Five months ended"), box(140, 20, "Years ended 31 March"),
             box(260, 20, "31 August"), box(100, 35, "2018"), box(180, 35, "2019"), box(260, 35, "2020")]
    if defect == "absent":
        lines.clear()
    if defect == "wrong_owner":
        lines[0] = box(140, 10, "Five months ended")
    if defect == "year":
        lines[-1] = box(260, 35, "2021")
    if defect == "offset":
        lines[0] = box(260, -12, "Five months ended")
    if defect == "date":
        original = original.replace("31 August", "31 July")
    if defect == "ambiguous":
        original += "\n" + original
    table = SimpleNamespace(table_id="x", page=3, raw_header_lines=raw,
        column_periods=[None, "FY2018", "FY2019", "5M2020"], rows=[SimpleNamespace(alignment_status="resolved")])
    page = SimpleNamespace(page_number=3, text=original, text_blocks=[dict(lines=lines)], tables=[table])
    reader = Reading(SimpleNamespace(pages=[page], outline=[]), [3])
    if defect:
        assert not reader.headers
    else:
        header = reader.headers[3, "x"]
        assert original[header.start:header.end] == original
        assert header.dates == {"FY2018": "2018-03-31", "FY2019": "2019-03-31", "5M2020": "2020-08-31"}
        assert period_label(SimpleNamespace(period="5M2020"), header.dates["5M2020"]) == "2020年五个月"


@pytest.mark.parametrize("earlier,later", [("", ""), ("Other ", ""), ("", " 300"), ("", "\nFees 40 (60)")])
def test_only_a_unique_full_labelled_row_can_supply_an_original_quote(earlier, later):
    from adaptive_document_agent.agent.guided.reading import _printed_row, split_passages
    row = SimpleNamespace(cells=["Fees", "40", "(60)"])
    table = SimpleNamespace(rows=[row])
    printed = "Fees . . . . . 40  (60)"
    page = SimpleNamespace(text=earlier + printed + later, page_number=1)
    passages = {f"P1.{i}": p for i, p in enumerate(split_passages(page, limit=16), 1)}
    trace = _printed_row(table, 0, page, passages, None)
    if earlier or later:
        assert trace == {}
    else:
        assert trace["row_references"] == list(passages)
        assert trace["printed_row"] == printed
        assert trace["row_span"] == [0, len(printed)]
