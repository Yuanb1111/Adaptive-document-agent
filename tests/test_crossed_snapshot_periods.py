"""A date belongs to a data column only at a proven intersection of header spans."""

import pytest

from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.validation import ExtractionValidator


class SnapshotPage:
    text = ""

    def __init__(self, last_date="As of July 31,"):
        self.words = []
        self.edges = []
        for y, groups in [
            (10, [(200, 390, "As of March 31,"), (400, 490, "As at May 31,"), (500, 590, last_date)]),
            (26, [(200, 290, "2022"), (300, 390, "2023"), (400, 590, "2024")]),
        ]:
            for left, right, label in groups:
                self.edges.append(dict(x0=left, x1=right, top=y+11, orientation="h"))
                x = (left + right)/2 - len(label)*2
                for word in label.split():
                    self.word(word, x, y)
                    x += 4*(len(word)+1)
        for y, label, values in [(50, "Samples", ["20", "30", "40", "52"]),
                                 (65, "Readings", ["14", "11", "85", "15"])]:
            self.word(label, 20, y)
            for right, value in zip((290, 390, 490, 590), values):
                self.word(value, right-len(value)*4, y)

    def word(self, text, x, y):
        self.words.append(dict(x0=x, x1=x+len(text)*4, top=y, bottom=y+9, text=text))

    def extract_words(self, **kwargs):
        return self.words


def test_crossed_snapshot_underlines_bind_all_columns_and_preserve_evidence():
    table, = BorderlessTableExtractor().extract(SnapshotPage(), 7)
    assert table.column_periods == [None, "2022-03-31", "2023-03-31", "2024-05-31", "2024-07-31"]
    facts = ObservationExtractor()._table_observations(table)
    assert len(facts) == 8
    assert [(f.period, f.raw_value) for f in facts[:4]] == list(zip(table.column_periods[1:], table.raw_cells[0][1:]))
    assert all(f.as_of_date == f.period == f.evidence[0].column_label for f in facts)
    assert table.raw_header_lines == ["As of March 31, As at May 31, As of July 31,", "2022 2023 2024"]
    assert ExtractionValidator().validate(facts).valid


@pytest.mark.parametrize("defect", ["no_rules", "missing_date", "wrong_year_width", "duplicate", "invalid"])
def test_uncertain_spans_never_fill_a_year_or_day(defect):
    page = SnapshotPage({"duplicate": "As at May 31,", "invalid": "As of April 31,"}.get(defect, "As of July 31,"))
    if defect == "no_rules":
        page.edges.clear()
    elif defect == "missing_date":
        page.edges.pop(1)
    elif defect == "wrong_year_width":
        page.edges[-1]["x1"] -= 10
    table, = BorderlessTableExtractor().extract(page, 7)
    assert not any(table.column_periods)
    assert table.raw_cells[0][1:] == ["20", "30", "40", "52"]
    assert any("ambiguous" in w for w in table.warnings)
    assert not ExtractionValidator().validate(ObservationExtractor()._table_observations(table)).valid
