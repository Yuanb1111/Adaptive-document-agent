"""Round-trip a synthetic financial table through the real parser, authoring and native exporter."""
import io
import json
from zipfile import ZipFile

import pymupdf
import pytest
from openpyxl import load_workbook
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE, XL_MARKER_STYLE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.rows import row_choices, signed_order
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import RowChoice
from adaptive_document_agent.services.fourier_brand import PRIMARY, TEXT
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import BUNDLED_TEMPLATE_PATH, build_presentation
from adaptive_document_agent.services.qa_reporter import run_comprehensive_qa
from tests.test_fourier_output_brand import _artwork
from tests.test_guided_report import paper, Gateway


def financial_paper(extra=0, *, fourth_year=False):
    with pymupdf.open(stream=paper(extra), filetype="pdf") as pdf:
        pg = pdf[extra]
        pg.insert_text((50, 140), "FINANCIAL INFORMATION")
        pg.insert_text((250, 175), "For the year ended December 31,")
        for x, year in [(245, "2021"), (340, "2022"), (440, "2023")]:
            pg.insert_text((x, 195), year)
        pg.insert_text((285, 215), "(RMB in thousands)")
        values = [
            ["Sales", "44,123", "52,187", "87,901"],
            ["Cost of sales", "(22,301)", "(23,820)", "(48,920)"],
            ["Gross profit", "21,822", "28,367", "38,981"],
            ["Operating expenses", "(33,122)", "(40,582)", "(61,029)"],
            ["Net losses", "(11,300)", "(12,215)", "(22,048)"],
        ]
        columns = [50, 245, 340, 440]
        if fourth_year:
            pg.insert_text((525, 195), "2024")
            columns.append(525)
            for row, value in zip(values, ["92,385", "(52,425)", "39,960", "(65,072)", "(25,112)"]):
                row.append(value)
        for i, row in enumerate(values):
            for x, val in zip(columns, row):
                pg.insert_text((x, 240 + 20 * i), val)
        return pdf.tobytes()


class TableGateway(Gateway):
    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ not in {"OutlineCopy", "OutlineCopyEdit"}:
            return answer
        request = json.loads(messages[1]["content"].split("\n")[1])
        visual = request["section"]["visual"]
        if visual not in {"chart", "table"}:
            return answer
        draft = answer.pages[0]
        draft.display = visual
        choices = request["grids"][0]["choices"]
        labels = ["销售额", "销售成本", "毛利", "经营支出", "净亏损"]
        selected = {"financials": range(5), "earnings": [0, 2], "investment": [1, 3],
                    "position": [4], "cash": [3]}[draft.key]
        draft.rows = [RowChoice(row=choices[i][0], label=labels[i]) for i in selected]
        draft.points[0].text = "公司在2023年销售额达87,901千元，毛利为38,981千元。"
        return answer


def run_table(extra=0):
    return DocumentOrchestrator(TableGateway()).analyse_pdf(
        financial_paper(extra), report_outline=load_outline("investment-review"))


def test_signed_row_comparisons_do_not_impute_blanks_or_mix_durations():
    from types import SimpleNamespace
    def order(raw, comparable=True):
        return signed_order(SimpleNamespace(chartable=comparable,
                            cells=[SimpleNamespace(raw_value=v) for v in raw]))
    assert order(["41,002", "41,023", "25,310", "25,310"]) == "<>="
    assert order(["(30.02)", "(30.01)", "0", "-4.9"]) == "<<>"
    assert order(["33.1", "32.8"], comparable=False) is None
    for gap in ("-", "–", "", "N/A", "1,2", "123456789123456789.42"):
        assert order(["12.8", gap]) is None


def test_chart_preserves_decimal_tokens_in_native_and_spreadsheet_data():
    from decimal import Decimal
    from pptx.chart.data import CategoryChartData
    from pptx.util import Inches
    from adaptive_document_agent.services.guided_exhibits import add_values
    from adaptive_document_agent.services.guided_workbook import _sheet, verify_workbook
    values = [9.3, -19.4, 0.0073, 1234.56]
    grid = dict(periods=["甲", "乙", "丙", "丁"], series=[dict(label="读数", values=values)])
    series = CategoryChartData()
    series.categories = grid["periods"]
    add_values(series, "读数", values, "#,##0.####")
    deck = Presentation()
    page = deck.slides.add_slide(deck.slide_layouts[6])
    page.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, *map(Inches, (1, 1, 5, 3)), series)
    buf = io.BytesIO()
    deck.save(buf)
    native = Presentation(buf).slides[0].shapes[0].chart
    assert list(native.series[0].values) == values
    verify_workbook(native, grid)
    cells = _sheet(native.part.part_related_by(RT.PACKAGE).blob)
    assert [cells[f"B{n}"] for n in range(2, 6)] == list(map(Decimal, ["9.3", "-19.4", "0.0073", "1234.56"]))


def test_guided_source_rows_keep_original_values_and_signed_editable_charts():
    result = run_table()
    assert is_complete(result), result.failure_details
    qa = run_comprehensive_qa(result, auto_repair=False)
    assert not qa.critical_errors, qa.critical_errors
    data = build_presentation(result)
    deck = Presentation(io.BytesIO(data))
    assert len(deck.slides) == 16
    assert result.presentation_slide_counts == dict(total=16, body=15, data_index=1)
    grid, = [shape.table for slide in deck.slides for shape in slide.shapes if shape.has_table]
    charts = [shape.chart for slide in deck.slides for shape in slide.shapes if shape.has_chart]
    assert grid.cell(2, 1).text == "(22,301)" and grid.cell(0, 0).text == "人民币千元"
    assert len(charts) == 6 and list(charts[4].series[0].values) == [-11300, -12215, -22048]
    assert [ch.chart_type for ch in charts[4:]] == [XL_CHART_TYPE.LINE_MARKERS]*2
    for index in (8, 9):
        paired = [s.chart for s in deck.slides[index].shapes if s.has_chart]
        assert [c.chart_type for c in paired] == [XL_CHART_TYPE.COLUMN_CLUSTERED, XL_CHART_TYPE.LINE_MARKERS]
        assert len(result.presentation_plan.slides[index].chart_ids) == 2
    assert _artwork(Presentation(str(BUNDLED_TEMPLATE_PATH))) == _artwork(deck)
    assert deck.slides[0].slide_layout == deck.slide_layouts[0]
    assert deck.slides[-1].slide_layout == deck.slide_layouts[14]
    cover = {s.name: s.text_frame.paragraphs[0].font for s in deck.slides[0].shapes if s.has_text_frame}
    assert cover["composed:subject"].size.pt == 36 and cover["composed:title"].size.pt == 26
    for index, slide in enumerate(list(deck.slides)[1:-1], 1):
        plan = result.presentation_plan.slides[index]
        for text, size, color in ((plan.title, 32, TEXT), (plan.message, 18, PRIMARY)):
            shape = next(s for s in slide.shapes if s.has_text_frame and s.text == text)
            font = shape.text_frame.paragraphs[0].font
            assert (font.name, font.size.pt, str(font.color.rgb)) == ("Arial", size, color)
        assert all(s.text_frame.paragraphs[0].font.size.pt == 16 for s in slide.shapes
                   if s.name.startswith("composed:text-"))
    assigned = {}
    for chart in charts:
        assert all(int(n.get("val")) > 0 for n in chart._chartSpace.xpath(".//c:axId|.//c:crossAx"))
        workbook = chart.part.part_related_by(RT.PACKAGE)
        sheet = load_workbook(io.BytesIO(workbook.blob), read_only=True).active
        matrix = list(sheet.values)
        assert [row[0] for row in matrix[1:]] == [c.label for c in chart.plots[0].categories]
        for col, series in enumerate(chart.series, 1):
            assert matrix[0][col] == series.name
            assert [row[col] for row in matrix[1:]] == list(series.values)
            color = str(series.format.fill.fore_color.rgb)
            if chart.chart_type == XL_CHART_TYPE.LINE_MARKERS:
                assert not series.smooth and series.marker.style == XL_MARKER_STYLE.CIRCLE
                assert str(series.format.line.color.rgb) == str(series.marker.format.fill.fore_color.rgb) == color
                if max(series.values) < 0:
                    assert chart.value_axis.minimum_scale < min(series.values)
                    assert chart.value_axis.maximum_scale == 0
                else:
                    assert chart.value_axis.minimum_scale == 0
                    assert chart.value_axis.maximum_scale > max(series.values)
            else:
                assert not series.invert_if_negative
            assert assigned.setdefault(series.name, color) == color
    grid.cell(2, 1).text = "22,301"
    with pytest.raises(ValueError, match="source cells"):
        verify_guided_export(deck, result)


@pytest.mark.parametrize("periods, amounts, kind", [
    (["2020年", "2021年", "2022年*"], [1, 4, 10], "line"),
    (["2020财年", "2021财年", "2022财年"], [-4, -3, -6], "line"),
    (["2020年", "2021年", "2023年"], [1, 2, 9], "bar"),
    (["2020年", "2021年", "2022年上半年"], [6, 8, 3], "bar"),
    (["2020年", "2021年", "2022财年"], [5, 6, 7], "bar"),
    (["2020年", "2021年", "2022年"], [5, -6, 7], "bar"),
    (["2020年", "2021年"], [5, 6], "bar"),
])
def test_single_series_trend_needs_consecutive_comparable_years(periods, amounts, kind):
    from adaptive_document_agent.services.guided_exhibits import plot_kind
    grid = dict(periods=periods, series=[dict(raw=list(map(str, amounts)), values=amounts)])
    assert plot_kind(grid) == kind
    assert plot_kind(grid, compact=True) == "horizontal_bar"


def test_relocated_financial_evidence_preserves_values_and_updates_slide_sources():
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.review import submission
    from adaptive_document_agent.agent.guided.writer import _catalog

    result = run_table(extra=4)
    assert is_complete(result), result.failure_details
    assert len(result.charts) == 6
    assert all(c.source_pages == [5] for c in result.charts)
    deck = Presentation(io.BytesIO(build_presentation(result)))
    reading = Reading(result.document, result.guided_report.scope)
    rows = row_choices(result.document, result.observations)
    catalog = _catalog(rows, {5}, reading)
    checks = {label: group["signed_order"][key] for group in catalog
              for key, label, raw in group["choices"]}
    assert checks["Sales"] == "<<" and checks["Cost of sales"] == ">>"
    reviewed = submission(result, reading, rows)
    for section, slide in zip(result.guided_report.outline.sections, deck.slides):
        if any(s.has_chart or s.has_table for s in slide.shapes):
            notes = json.loads(slide.notes_slide.notes_text_frame.text)
            assert notes["series"] and all(x["page"] == 5 for x in notes["series"])
            assert all(x["page"] in (5, 6) for x in notes["evidence"].values())
            for entry, exhibit in zip(notes["series"], reviewed[section.key]["exhibits"], strict=True):
                assert entry["header_references"] == ["P5.1"]
                assert entry["period_ends"] == ["2021-12-31", "2022-12-31", "2023-12-31"]
                lo, hi = entry["header_span"]
                assert entry["printed_header"] == reading.pages[5].text[lo:hi]
                assert "For the year ended December 31," in entry["printed_header"]
                row_lo, row_hi = entry["row_span"]
                assert entry["printed_row"] == exhibit["printed_row"] == reading.pages[5].text[row_lo:row_hi]
                assert entry["row_references"] == catalog[0]["row_references"][entry["row"]]
                assert entry["series"] in entry["printed_row"]
                assert all(cell in entry["printed_row"] for cell in entry["raw"])
                for key in ("header_references", "period_ends", "printed_header", "header_span"):
                    assert entry[key] == exhibit[key] == catalog[0][key]
    slide = next(s for s in deck.slides if any(t.has_chart for t in s.shapes))
    notes = json.loads(slide.notes_slide.notes_text_frame.text)
    notes["series"][0]["period_ends"][0] = "2021-09-30"
    slide.notes_slide.notes_text_frame.text = json.dumps(notes, ensure_ascii=False)
    with pytest.raises(ValueError, match="source notes"):
        verify_guided_export(deck, result)


def test_modified_scale_or_sign_cannot_enter_an_exhibit():
    result = run_table()
    assert is_complete(result), result.failure_details
    rows = row_choices(result.document, result.observations)
    row = next(r for r in rows.values() if r.cells[0].raw_value == "(22,301)")
    first = row.cells[0]
    first.value = -first.value
    assert not any(first.id == c.id for r in row_choices(result.document, result.observations).values()
                   for c in r.cells)
    assert not is_complete(result)


def test_signed_workbook_must_match_even_if_the_graphics_and_caches_are_unchanged():
    result = run_table()
    deck = Presentation(io.BytesIO(build_presentation(result)))
    chart = next(shape.chart for slide in deck.slides for shape in slide.shapes if shape.has_chart)
    part = chart.part.part_related_by(RT.PACKAGE)
    original = part.blob
    for new_value, expected in [(b"<v>-44123</v>", "workbook differs"),
                                (b"<f>44123</f><v>44123</v>", "literal cells")]:
        edited = io.BytesIO()
        with ZipFile(io.BytesIO(original)) as old, ZipFile(edited, "w") as new:
            for item in old.namelist():
                data = old.read(item)
                if item == "xl/worksheets/sheet1.xml":
                    assert b"<v>44123</v>" in data
                    data = data.replace(b"<v>44123</v>", new_value)
                new.writestr(item, data)
        part.blob = edited.getvalue()
        assert chart.series[0].values[0] == 44123
        with pytest.raises(ValueError, match=expected):
            verify_guided_export(deck, result)
    part.blob = original
    deck.slides[3].shapes.add_textbox(0, 0, 1000, 1000).text = "另一项未经审阅的预测"
    with pytest.raises(ValueError, match="unexpected text"):
        verify_guided_export(deck, result)


def test_chart_labels_are_literals_before_workbook_composition():
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.writer import check_page
    result = run_table()
    report = result.guided_report
    draft = next(p for p in report.pages if p.display == "chart")
    section = next(s for s in report.outline.sections if s.key == draft.key)
    rows = row_choices(result.document, result.observations)
    for label in ("=A", "{=A}", "https://label", "mailto:label"):
        draft.rows[0].label = label
        with pytest.raises(ValueError, match="plain metric label"):
            check_page(section, draft, Reading(result.document, report.scope), rows, set(report.scope))


@pytest.mark.parametrize("field", ["audit", "page", "cell", "table"])
def test_modified_cell_origin_or_assurance_cannot_enter_an_exhibit(field):
    result = run_table()
    rows = row_choices(result.document, result.observations)
    first = next(r.cells[0] for r in rows.values() if r.cells[0].raw_value == "(22,301)")
    if field == "audit":
        first.audited_status = "unaudited"
    elif field == "page":
        first.evidence[0].page += 1
    elif field == "cell":
        first.evidence[0].text = "22,301"
    else:
        first.evidence[0].table_id = "other"
    assert not any(first.id == c.id for r in row_choices(result.document, result.observations).values()
                   for c in r.cells)
    assert not is_complete(result)


@pytest.mark.parametrize("statement", ["2023年全年业绩未经审计。", "所有期间均已审计。"])
def test_column_assurance_must_not_be_transferred_to_other_periods(statement):
    from adaptive_document_agent.agent.guided.reading import Reading
    from adaptive_document_agent.agent.guided.writer import check_page
    result = run_table()
    report = result.guided_report
    draft = next(p for p in report.pages if p.display == "table")
    section = next(s for s in report.outline.sections if s.key == draft.key)
    rows = row_choices(result.document, result.observations)
    draft.points[0].text += statement
    with pytest.raises(ValueError, match="audit status"):
        check_page(section, draft, Reading(result.document, report.scope), rows, set(report.scope))


def test_chinese_paragraphs_preserve_amounts_and_do_not_orphan_punctuation():
    from adaptive_document_agent.services.guided_typography import point_copy
    text = ("公司在2023年销售额达87,901千元，毛利为38,981千元。"
            "应核对经营费用的变动与生产线扩张的关系，评估现有销售规模能否覆盖扩张支出。")
    lines = point_copy(text, True).split("\v")
    assert len(lines) in (4, 5)
    assert "".join(lines) == text
    assert not any(line.startswith(("，", "。", "、", "）")) for line in lines)
    assert all(any(number in line for line in lines) for number in ("87,901千元", "38,981千元"))


def test_text_capacity_uses_real_width_and_keeps_english_currency_units():
    from adaptive_document_agent.services.guided_typography import body_lines, point_copy
    text = ("独立机构预计市场规模由2023年的US$211.5 million增至2028年的US$1,282.7 million。"
            "同期，配套市场由US$137.4 million增至US$614.1 million。该机构受公司委托，预测尚未得到验证。")
    assert len(text) > 110
    lines = point_copy(text, False).split("\v")
    assert "".join(lines) == text and body_lines(text, False) <= 4
    for amount in ["US$211.5 million", "US$1,282.7 million", "US$614.1 million"]:
        assert any(amount in line for line in lines)
    assert body_lines("成长空间" * 42, False) > 4
    assert body_lines("成长空间" * 28, True) > 5


@pytest.mark.parametrize("sign", [-1, 1])
def test_dense_chart_keeps_all_data_labels_on_separate_bars(sign):
    from adaptive_document_agent.services.guided_exhibits import chart, _horizontal
    from pptx.enum.chart import XL_CHART_TYPE
    years = ["2019", "2020", "2021", "2022"]
    grid = dict(unit="人民币千元", periods=years, series=[])
    for i in range(3):
        numbers = [sign * (1234567 + 100 * i + j) for j in range(4)]
        grid["series"].append(dict(label=f"指标{i}", raw=[f"{n:,}" for n in numbers], values=numbers))
    assert _horizontal(grid)
    assert not _horizontal(dict(grid, series=grid["series"][:1]))
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    chart(slide, grid, {s["label"]: "7A24FD" for s in grid["series"]})
    native = slide.shapes[-1].chart
    assert native.chart_type == XL_CHART_TYPE.BAR_CLUSTERED
    assert native.value_axis.minimum_scale <= 0 <= native.value_axis.maximum_scale
    assert native.value_axis.minimum_scale < min(s["values"][0] for s in grid["series"])
    assert native.value_axis.maximum_scale > max(s["values"][-1] for s in grid["series"])
    assert [list(s.values) for s in native.series] == [s["values"] for s in grid["series"]]
