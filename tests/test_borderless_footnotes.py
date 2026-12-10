"""Label annotations must not become data columns; preserve real negatives."""

import pytest

from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.numeric_parser import parse_number
from adaptive_document_agent.extraction.table_reconstructor import TableReconstructor
from adaptive_document_agent.validation.presentation_data_qa import validate_presentation_data
from tests.test_borderless_alignment_regressions import PositionedPage, TextPage, result_for


@pytest.mark.parametrize("label,expected", [
    ("Completion rate(7)(12)", "Completion rate"),
    ("Adjusted score (reported)(4)", "Adjusted score (reported)"),
    ("Response rate(2)", "Response rate"),
])
def test_attached_label_footnotes_are_not_numeric_cells(label, expected):
    row = BorderlessTableExtractor._parse_row(0, f"{label} (2) (4) (8)")
    assert row.label == expected
    assert row.values == ["(2)", "(4)", "(8)"]


def test_adjacent_accounting_values_are_not_label_annotations():
    # There is no evidenced cell separator; never fix this by deleting '(4)'.
    assert BorderlessTableExtractor._parse_row(0, "Change (2)(4) (8)") is None


@pytest.mark.parametrize("raw", ["(12.5)%", "(12.5) %", "(12.5％)", "(12.5)％", "(12.5%)"])
def test_accounting_percent_preserves_source_and_negative_sign(raw):
    number = parse_number(raw)
    assert number.raw_value == raw and number.value == -12.5 and number.unit == "percent"


class FootnotedPage(PositionedPage):
    def __init__(self, prefix="Completion rate for", continuation="ABC systems", marker="(7)(12)"):
        self.words = []
        self.row("Year ended December 31,", 10, 270)
        for year, center in zip(("2020", "2021", "2022"), (295, 415, 535)):
            self.word(year, 30, center)
        self.values("Overall completion(1)", 55, ("10%", "20%", "30%"))
        self.values("Other completion(3)", 75, ("15%", "25%", "35%"))
        self.row(prefix, 95, 30)
        self.values(continuation + marker, 106, ("12%", "22%", "32%"), left=40)
        self.row("Adjusted change (reported", 126, 30)
        self.values("measure)(4)", 137, ("(8.5)%", "(4.5)%", "(2.5)%"), left=40)

    def values(self, label, y, values, left=30):
        self.row(label, y, left)
        for right, value in zip((305, 425, 545), values):
            self.word(value, y, right-len(value)*2)


@pytest.mark.parametrize("prefix,continuation", [("Completion rate for", "ABC systems"),
    ("Energy output from", "Solar units"), ("Survey participation in", "Regional teams")])
def test_wrapped_uppercase_labels_use_geometry_not_domain_keywords(prefix, continuation):
    table = BorderlessTableExtractor().extract(FootnotedPage(prefix, continuation), 1)[0]
    assert table.column_periods == [None, "FY2020", "FY2021", "FY2022"]
    assert len(table.rows) == 4
    assert table.rows[2].cells[0] == prefix + " " + continuation
    assert table.rows[3].cells == ["Adjusted change (reported measure)", "(8.5)%", "(4.5)%", "(2.5)%"]
    assert all(r.alignment_status == "resolved" for r in table.rows)
    assert any("(7)(12)" in line for line in table.raw_body_lines)
    rebuilt = TableReconstructor().reconstruct(table)
    assert rebuilt.raw_body_lines == table.raw_body_lines
    result = result_for(rebuilt)
    assert len(result.observations) == 12
    assert [o.value for o in result.observations[-3:]] == [-8.5, -4.5, -2.5]
    assert not validate_presentation_data(result)


def test_section_heading_and_bullet_child_are_not_joined():
    page = FootnotedPage(prefix="Service categories:", continuation="– Support teams")
    table = BorderlessTableExtractor().extract(page, 1)[0]
    labels = [r.cells[0] for r in table.rows]
    assert "Service categories" in labels and "Support teams" in labels


def test_footnote_fix_does_not_resolve_real_missing_columns_without_geometry():
    page = TextPage("Year ended December 31,\n2020 2021 2022\n"
                    "First measure(2)(3) 10 20 30\nSecond measure(4) 40 50 60\nSparse measure(5)(6) (2) (4)\n")
    table = BorderlessTableExtractor().extract(page, 1)[0]
    assert table.rows[-1].cells[1:] == ["(2)", "(4)", None]
    assert table.rows[-1].alignment_status == "ambiguous"
    assert any(i.code == "ambiguous_table_alignment" for i in validate_presentation_data(result_for(table)))


def test_numbered_small_print_is_retained_outside_analytical_rows():
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from adaptive_document_agent.extraction.table_extractor import TableExtractor
    stream = BytesIO()
    pdf = Canvas(stream, pagesize=(600, 800))
    pdf.setFont('Helvetica', 10)
    pdf.drawString(30, 760, 'Reported figures for the three periods.')
    for x, year in zip((300, 390, 490), ('2021', '2022', '2023')):
        pdf.drawRightString(x, 700, year)
    pdf.drawString(30, 680, 'Notes receivable')
    for x, value in zip((300, 390, 490), ('28', '36', '40')):
        pdf.drawRightString(x, 680, value)
    pdf.setFont('Helvetica', 8)
    pdf.drawString(30, 650, 'Notes:')
    notes = []
    for n, y in [(1, 630), (2, 597)]:
        first = f'({n}) The reported figure uses the previous period as its base'
        continuation = 'and is multiplied by 100%.'
        pdf.drawString(30, y, f'({n})')
        pdf.drawString(50, y, first.split(' ', 1)[1])
        pdf.drawString(50, y - 11, continuation)
        notes.append(first + '\n' + continuation)
    pdf.save()
    extractor = TableExtractor()
    tables = extractor.extract(stream.getvalue())[1]
    table, = [t for t in tables if t.table_id.startswith('borderless_table_')]
    assert [row.cells for row in table.rows] == [['Notes receivable', '28', '36', '40']]
    assert table.raw_footnotes == notes
    assert table.raw_body_lines == ['Notes receivable 28 36 40']


def test_only_numbered_annotation_heading_ends_previous_period_scope():
    find = BorderlessTableExtractor._nearest_year_header
    assert find(['2020 2021', 'Notes:', '(1) Defined as follows', 'value'], 3) == (None, [])
    assert find(['2020 2021', 'Notes:', 'Notes receivable 12 13'], 2)[1] == ['2020', '2021']
    assert find(['2020 2021', 'Notes:', '(1) Defined below', '2022 2023', 'Units 4 5'], 4)[1] == ['2022', '2023']


def test_archived_footnote_requires_exact_unused_paragraph_and_hanging_indent():
    from adaptive_document_agent.models.table import TableRow
    from adaptive_document_agent.validation.archived_table_notes import archived_annotation_rows
    page = TextPage('2020 2021 2022\nNotes receivable 11 21 31\n')
    table, = BorderlessTableExtractor().extract(page, 1)
    first, last = '(1) The result uses the base period', 'and is multiplied by 100%.'
    label = 'Notes ' + first + ' and is multiplied by'
    cells = [label, '100%', None, None]
    table.rows.append(TableRow(cells=cells, page=1, alignment_status='ambiguous'))
    table.raw_cells.append(cells)
    table.raw_body_lines.extend(['Notes:', first, last])
    result = result_for(table)
    document_page = result.document.pages[0]
    document_page.text = '\n'.join(table.raw_body_lines)
    block = dict(text=first + '\n' + last, lines=[
        dict(text='(1)', bbox=[30, 200, 40, 208]),
        dict(text=first[4:], bbox=[55, 200, 230, 208]),
        dict(text=last, bbox=[55, 212, 220, 220])])
    document_page.text_blocks = [dict(text='Notes:'), block]
    assert archived_annotation_rows(table, document_page, result.observations) == {1}
    obs = result.observations[0].model_copy(deep=True)
    obs.evidence[0].row_label = label
    assert not archived_annotation_rows(table, document_page, [obs])
    block['lines'][-1]['bbox'][0] = 155
    assert not archived_annotation_rows(table, document_page, [])
    assert any(i.code == 'ambiguous_table_alignment' and i.severity == 'CRITICAL'
               for i in validate_presentation_data(result))
