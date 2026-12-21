"""Header-only units in a digital PDF before table discovery."""
from types import SimpleNamespace

import pymupdf
import pytest

from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.pdf_parser import PDFParser
from adaptive_document_agent.models.summary import SummaryFact
from adaptive_document_agent.services.summary_validation import fact_errors


def _page(*, second_symbol=True):
    with pymupdf.open() as pdf:
        sheet = pdf.new_page()

        def text(x, y, label, size=10):
            sheet.insert_text((x, y), label, fontsize=size)

        def centered(x, y, label):
            text(x - pymupdf.get_text_length(label, fontsize=10) / 2, y, label)

        centered(260, 48, 'Year ended December 31')
        for x, year in [(200, '2018'), (340, '2019')]:
            centered(x, 64, year)
            centered(x-35, 80, 'Amount')
            centered(x+35, 80, 'Margin')
            centered(x-35, 96, 'USD')
            if second_symbol or year == '2018':
                centered(x+35, 96, '%')
        for y, label, values in [(112, 'North', ['(2)', '12.3', '56', '18.4']),
                                 (128, 'South', ['44', '10.1', '28', '30.5']),
                                 (144, 'Group', ['42', '11.2', '84', '22.8'])]:
            text(45, y, label)
            if label == 'North':
                text(46.9 + pymupdf.get_text_length(label, fontsize=10), y-5, '(1)', size=7)
            for x, value in zip([165, 235, 305, 375], values):
                centered(x, y, value)
        return PDFParser().parse(pdf.tobytes(), extract_tables=False).pages[0]


def _errors(page, text, source=None):
    result = SimpleNamespace(document=SimpleNamespace(pages=[page]), observations=[])
    source = source or page.text.strip()
    fact = SummaryFact(label='Regional mix', text=text, source_quote=source, source_pages=[1])
    return fact_errors(fact, result, source, 1, literal_reading=True)


def test_separate_raised_note_preserves_negative_cell_and_source_before_discovery():
    page = _page()
    assert not page.tables
    assert '(1)' in [word[-1] for word in page.table_word_boxes]
    original = page.model_dump()
    table, = BorderlessTableExtractor().extract(page, 1)
    assert table.raw_cells[0][:2] == ['North(1)', '(2)']
    assert table.rows[0].cells[:2] == ['North', '(2)']
    assert table.column_periods == [None, 'FY2018', 'FY2018', 'FY2019', 'FY2019']
    assert set(table.positioned_percent_headers) == {2, 4}
    assert not _errors(page, 'North margins were 12.3% and 18.4%, respectively.')
    assert not _errors(page, 'Group margins were 11.2% and 22.8% in 2018 and 2019, respectively.')
    assert not _errors(page, 'Group margins were 22.8% and 11.2% in 2019 and 2018, respectively.')
    assert page.model_dump() == original


@pytest.mark.parametrize('text', [
    'Group margin was 42%.',
    'North margin was 2%.',
    'Group margins were 10.1% and 30.5%, respectively.',
    'Group margins were 22.8% and 11.2%, respectively.',
    'Group margins were 11.2% and 22.8% in 2019 and 2018, respectively.',
    'Group margin was 22.8% in 2018.',
    'Group margin was 12.3%.',
])
def test_complete_quote_does_not_authorize_another_column_row_or_period(text):
    assert _errors(_page(), text)


def test_another_unit_or_an_omitted_tier_cannot_authorize_a_percent():
    page = _page(second_symbol=False)
    assert not _errors(page, 'Group margin was 11.2%.')
    assert _errors(page, 'Group margin was 22.8%.')
    assert _errors(page, 'Group margin was 11.2%.', page.text[page.text.index('North'):])


def test_only_raised_adjacent_marker_is_attached():
    from adaptive_document_agent.extraction.borderless_layout import reading_words
    for marker in [(31, 10, 39, 20, '(2)'), (52, 8, 59, 15, '(2)'), (31, 5, 38, 10, '(2)')]:
        page = SimpleNamespace(table_word_boxes=[(5, 10, 30, 20, 'Net'), marker])
        assert [word['text'] for word in reading_words(page)] == ['Net', '(2)']


def test_interim_and_annual_columns_sharing_one_year_stay_separate():
    from adaptive_document_agent.services.brief_percentage_rows import PercentageRow, percentage_row_errors
    rows = {PercentageRow('Group', 8, ('FY2018', 'FY2019', '6M2019', '6M2020'),
                          ('12', '13', '14', '15'))}
    claim = ('Sales in 2018 and 2019 and the six months ended June 30, 2019 and 2020. '
             'Group margins were 12%, 13%, 14% and 15%, respectively.')
    assert not percentage_row_errors(claim, rows)
    for invalid in (claim.replace('six', 'nine'), claim.replace('13%, 14%', '14%, 13%'),
                    'Group margin was 13% in 2019.'):
        assert 'page 8, row Group' in percentage_row_errors(invalid, rows)[0]
