"""Physical tiers can interleave across independently centered column groups."""
import pytest

from adaptive_document_agent.extraction.borderless_layout import SourceLine
from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.period_header_geometry import (
    conflicting_period_header, geometric_periods, period_header_start,
)


def tier(text, x, y):
    return SourceLine(text, [(0, len(text), x-20, x+20)], y, y+9)


def header(duration='nine'):
    lines = [tier('An unrelated item.', 100, 1), tier('For the '+duration, 200, 20),
             tier('For the year ended', 100, 28), tier('months ended', 200, 32),
             tier('March 31,', 100, 40), tier('December 31,', 200, 44)]
    years = SourceLine('2021 2022 2023 2024', [(5*i,5*i+4,40+i*50,60+i*50) for i in range(4)])
    return lines, years


@pytest.mark.parametrize('duration,months', [('three', 3), ('five', 5), ('8', 8), ('nine', 9), ('eleven', 11)])
def test_interleaved_counts_preserve_their_column_across_two_axes(duration, months):
    lines, years = header(duration)
    texts = [s.text for s in [*lines, years]]
    offset = period_header_start(texts,len(lines))
    assert offset == 1
    expected = ['FY2021','FY2022','FY2023',f'{months}M2024']
    assert geometric_periods(lines[offset:], years, 4) == expected
    assert geometric_periods(lines[offset:], years, 8) == [v for v in expected for _ in range(2)]
    assert not conflicting_period_header(texts[offset:], expected)
    assert conflicting_period_header(texts[offset:], [*expected[:-1], 'FY2024'])
    assert conflicting_period_header(texts[offset+1:], [*expected[:-1], 'FY2024'])


@pytest.mark.parametrize('defect', ['missing', 'wrong_column', 'duplicate_count', 'intervening',
                                    'missing_geometry', 'disjoint', 'prose'])
def test_orphan_duration_cannot_be_swallowed_by_annual_heading(defect):
    lines, years = header()
    if defect == 'missing':
        lines.pop(1)
    if defect == 'wrong_column':
        lines[1] = tier('For the nine', 100, 20)
    if defect == 'duplicate_count':
        lines.insert(1,tier('Three',200,16))
    if defect == 'intervening':
        lines[2] = tier('Unrelated',200,29)
    if defect == 'missing_geometry':
        lines[1].spans.clear()
    if defect == 'disjoint':
        lines[1].bottom = 11
    if defect == 'prose':
        lines[1] = tier('Shipment count was nine',200,20)
    assert geometric_periods(lines, years, 4) is None
    texts = [s.text for s in [*lines, years]]
    assert BorderlessTableExtractor._expand_periods(years.text.split(),4,texts,len(lines)) == [None]*4


def test_real_extractor_retains_split_duration_and_raw_data_from_staggered_headings():
    class Page:
        def extract_text(self, **kwargs):
            return ''

        def extract_words(self, **kwargs):
            words = []
            def word(text, x, top):
                words.append(dict(text=text, x0=x-10, x1=x+10, top=top, bottom=top+9))
            for text,x,y in [('For the three',310,10), ('For the year ended',190,18),
                             ('months ended',310,22), ('March 31,',190,30), ('June 30,',310,34)]:
                word(text,x,y)
            for x,year in zip([150,230,310],['2021','2022','2023']):
                word(year,x,48)
            for y, row in enumerate([['Batches','41','52','13'],['Units','172','199','44']]):
                for x,value in zip([45,150,230,310],row):
                    word(value,x,70+y*14)
            return words
    table, = BorderlessTableExtractor().extract(Page(),8)
    assert table.column_periods == [None,'FY2021','FY2022','3M2023']
    assert table.raw_header_lines[0] == 'For the three'
    assert table.rows[0].cells == ['Batches','41','52','13']
    assert table.rows[1].cells == ['Units','172','199','44']


@pytest.mark.parametrize("duration,months", [("Ninemonthsended", 9), ("3monthsended", 3),
                                              ("Sixmonthsended", 6), ("onemonthended", 1)])
def test_compact_interim_heading_cannot_be_lost_behind_the_annual_heading(duration, months):
    # The right-hand heading starts on a higher printed line. Each year owns
    # two columns. The annual heading alone would be close to the overall center.
    upper = tier(duration, 320, 10)
    lower = SourceLine("Years ended 31December 30June", [(0,5,165,189), (6,11,191,217),
                       (12,22,219,266), (23,29,304,336)], 21, 30)
    years = SourceLine("2020 2021 2022", [(0,4,160,180), (5,9,235,255), (10,14,310,330)])
    expected = ["FY2020"] * 2 + ["FY2021"] * 2 + [f"{months}M2022"] * 2
    assert geometric_periods([upper, lower], years, 6) == expected
    printed = [upper.text, lower.text, years.text]
    assert not conflicting_period_header(printed, expected)
    assert conflicting_period_header(printed, [*expected[:-2], "FY2022", "FY2022"])
    upper.spans.clear()
    assert geometric_periods([upper, lower], years, 6) is None
