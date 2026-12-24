"""Separate adjacent numbers and narrative using independently drawn column rules."""
import pymupdf
import pypdfium2
import pytest

from adaptive_document_agent.extraction import ruled_source_tables as ruled
from adaptive_document_agent.extraction.source_geometry import GeometryLine, Glyph
from adaptive_document_agent.extraction.source_table_audit import page_inventory_errors
from adaptive_document_agent.models import DocumentPage


COLUMNS = [(40, 126), (134, 172), (180, 222), (230, 520)]
GUIDES = [(a, 100, b) for a, b in COLUMNS]
ANCHORS = [(145, 161, "right"), (195, 211, "right"), (327, 347, "right")]


def line(y, *parts):
    words = [Glyph(text, a, y, b, y + 7, 9) for a, b, text in parts]
    return GeometryLine(words, y, y + 7, 9)


TITLE = line(88, (42, 81, "Lab"), (138, 166, "Hours"), (186, 214, "Share"),
             (314, 392, "Research area"))


def test_complete_underlines_identify_short_words_as_part_of_the_long_text_cell():
    rows = [TITLE, line(120, (42, 64, "North"), (145, 161, "750"), (195, 211, "7.5"),
                       (230, 242, "On"), (250, 274, "hold")),
            line(139, (42, 64, "East"), (145, 161, "100"), (195, 211, "1.0"),
                 (230, 318, "Established"), (327, 347, "1983")),
            line(151, (234, 246, "in"), (250, 285, "Paris"))]
    assert ruled._anchors(rows, 40) == ANCHORS
    assert ruled._grid(rows, 40, 520, [])[1][0][2] == '7.5 On hold'
    _, body, _ = ruled._grid(rows, 40, 520, GUIDES)
    assert body == [["North", "750", "7.5", "On hold"],
                    ["East", "100", "1.0", "Established 1983 in Paris"]]
    assert rows[1].text == "North 750 7.5 On hold"


@pytest.mark.parametrize('guides', [
    [], GUIDES[1:], GUIDES[:-1], [(40, 100, 520)], GUIDES[:-1] + [(221, 100, 520)],
    GUIDES[:-1] + [(224, 100, 520)], GUIDES[:-1] + [(230, 103, 520)],
    GUIDES[1:] + [(60, 100, 126)], GUIDES[:-1] + [(230, 100, 502)],
    [(a, 121, b) for a, b in COLUMNS], [(a, 80, b) for a, b in COLUMNS],
    GUIDES + [(44, 100, 112)], GUIDES + [(a, 103, b - (i == 0)) for i, (a, b) in enumerate(COLUMNS)],
])
def test_incomplete_overlapping_staggered_or_conflicting_rules_are_not_evidence(guides):
    assert not ruled._ruled_columns([TITLE], 120, ANCHORS, guides, 40, 520)


def test_only_one_consistent_partition_with_a_heading_in_every_column():
    assert ruled._ruled_columns([TITLE], 120, ANCHORS, GUIDES * 2, 40, 520) == tuple(COLUMNS)
    assert not ruled._ruled_columns([], 120, ANCHORS, GUIDES, 40, 520)
    assert not ruled._ruled_columns([GeometryLine(TITLE.words[1:], 88, 95, 9)], 120, ANCHORS, GUIDES, 40, 520)
    moved = ANCHORS[:2] + [(185, 202, "right")]
    assert not ruled._ruled_columns([TITLE], 120, moved, GUIDES, 40, 520)
    crossing = line(88, (41, 88, 'Lab'), (140, 167, 'Hours'), (199, 246, 'Shared'),
                    (250, 292, 'Description'))
    assert not ruled._ruled_columns([crossing], 120, ANCHORS, GUIDES, 40, 520)


@pytest.mark.parametrize('a,b', [(217, 232), (222, 228), (190, 245), (300, 529)])
def test_never_split_a_crossing_word_or_resolve_only_half_a_line(a, b):
    assert ruled._within_columns(line(150, (42, 55, "Lab"), (a, b, "Unknown")), COLUMNS) is None


def test_blank_columns_and_separate_percent_symbol_preserve_cell_order():
    values = line(150, (44, 65, 'Lab'), (187, 201, '4.0'), (204, 209, '%'),
                  (230, 243, 'In'), (249, 263, 'use'))
    assert ruled._within_columns(values, COLUMNS) == [0, 2, 2, 3, 3]


@pytest.mark.parametrize("description,cut", [
    ("Four months ended April 30, 2030", True),
    ("Latest survey on April 30, 2030", False),
    ("2029 to 2030", False),
])
def test_table_inside_prose_requires_a_scoped_header_and_body(description, cut):
    prose = line(20, (40, 512, "Report text " * 11))
    date = line(52, (40, 247, description))
    data = line(120, (42, 64, "East"), (145, 161, "100"), (195, 211, "1.0"),
                (230, 318, "Established"), (327, 347, "1983"))
    rules = [(40, 10, 520), (230, 100, 520), (40, 150, 520)]
    lines = [prose, date, TITLE, data]
    boundaries = ruled._band_boundaries(lines, rules, GUIDES, 380)
    assert ((40, 52, 520) in boundaries) == cut
    assert (230, 100, 520) not in boundaries
    assert len(ruled.table_regions(lines, boundaries, 380)) == int(cut)
    assert ruled._band_boundaries(lines[:-1], rules, GUIDES, 380) == rules
    assert ruled._band_boundaries(lines, rules, GUIDES[1:], 380) == rules


def lab_pdf(rotation):
    with pymupdf.open() as doc:
        page = doc.new_page(width=560, height=380)
        for y in (60, 215):
            page.draw_line((40, y), (520, y), width=.6)
        for a, y, b in GUIDES:
            page.draw_line((a, y), (b, y), width=.5)
        for y, items in [
            (95, [(42, "Lab"), (138, "Hours"), (186, "Share"), (305, "Research area")]),
            (115, [(143, "(hrs)"), (193, "(%)")]),
            (136, [(42, "Oaks"), (145, "458"), (192, "4.5"), (230, "On hold")]),
            (158, [(42, "Aster"), (145, "410"), (192, "4.1"), (230, "Field research founded in 1983")]),
            (180, [(42, "Ridge"), (145, "100"), (192, "1.0"), (230, "By appointment")]),
        ]:
            for x, text in items:
                page.insert_text((x, y), text, fontsize=9)
        if not rotation:
            return doc.tobytes()
        with pymupdf.open() as rotated:
            target = rotated.new_page(width=380, height=560)
            target.show_pdf_page(target.rect, doc, 0, rotate=rotation)
            return rotated.tobytes()


@pytest.mark.parametrize('rotation', [0, 90, 270])
def test_decoded_pdf_keeps_the_printed_values_and_narrative_in_separate_columns(rotation):
    raw = lab_pdf(rotation)
    with pymupdf.open(stream=raw, filetype='pdf') as pdf, pypdfium2.PdfDocument(raw) as decoded:
        native = decoded[0]
        text = native.get_textpage()
        try:
            tables, inventory = ruled.extract_ruled_source_tables(text, pdf[0], 1)
        finally:
            text.close()
            native.close()
    table, = tables
    assert table.raw_cells == [["Oaks", "458", "4.5", "On hold"],
                               ["Aster", "410", "4.1", "Field research founded in 1983"],
                               ["Ridge", "100", "1.0", "By appointment"]]
    assert table.raw_body_lines == [" ".join(row) for row in table.raw_cells]
    assert not page_inventory_errors(DocumentPage(page_number=1, raw_tables=tables,
                                                   source_table_inventory=inventory))
