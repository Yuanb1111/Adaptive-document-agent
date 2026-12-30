"""Raw PDF label positions supplement only the passages supplied to a reader."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.positioned_numbers import positioned_numbers, with_positions
from adaptive_document_agent.agent.guided.reading import Reading


def label(text, x, y):
    return dict(text=text, bbox=[x - 7, y, x + 7, y + 8])


def example():
    return [label("52", 122, 205), label("34", 72, 230), label("63", 172, 164),
            label("2018", 72, 250), label("2019", 122, 250), label("2020E", 172, 250)]


def test_page_positions_preserve_literal_labels_despite_different_extraction_order():
    text = "Volumes\n63\n52\n34\n2018  2019    2020E\nConsultant estimate."
    page = SimpleNamespace(page_number=6, text=text, text_blocks=[dict(lines=example())])
    reading = Reading(SimpleNamespace(pages=[page], outline=[]), [6])
    record, = reading.packet([6])
    for payload in (dict(original=[record]), dict(originals=[record]),
                    dict(originals=record["passages"]), dict(full_pages=[record]),
                    dict(originals={}, exhibit_pages=[record])):
        decorated = with_positions(reading, payload)
        axis, = decorated["label_positions"]
        assert axis["page"] == 6
        assert axis["year_labels"] == [["2018", 72, 250], ["2019", 122, 250], ["2020E", 172, 250]]
        assert axis["numbers_above"] == [["34", 72, 230], ["52", 122, 205], ["63", 172, 164]]
        assert "label_positions" not in payload
    assert reading.by_page[6] == {"P6.1": text}
    for partial in ({}, {"P6.1": text[15:]}, {"P1.1": text}):
        assert "label_positions" not in with_positions(reading, dict(originals=partial))
    reading.by_page[6] = {"P6.1": "63 52", "P6.2": "34 2018 2019 2020E"}
    assert "label_positions" not in with_positions(reading, dict(originals={"P6.2": reading.by_page[6]["P6.2"]}))


@pytest.mark.parametrize("change", ["missing", "collision", "between", "same_row", "repeated", "nonfinite"])
def test_positions_abstain_instead_of_repairing_incomplete_or_ambiguous_labels(change):
    lines = example()
    if change == "missing":
        lines.pop(1)
    elif change == "collision":
        lines.append(label("73", 72, 190))
    elif change == "between":
        lines[1] = label("34", 97, 220)
    elif change == "same_row":
        lines[:3] = [label("18", 72, 226), label("52", 122, 226), label("63", 172, 226)]
    elif change == "repeated":
        lines[3] = label("2019", 72, 250)
    else:
        lines[1]["bbox"][0] = float("nan")
    assert not positioned_numbers(SimpleNamespace(text_blocks=[dict(lines=lines)]))


@pytest.mark.parametrize("first", ["34", "134", "34.5", "34%", "34,000"])
def test_repeated_labels_require_all_occurrences_on_the_same_physical_page(first):
    lines = example()
    lines[0]["text"] = lines[1]["text"]
    lines[2]["text"] = "1,263.00"
    part = ("Earlier description. " * 42) + first + "\n"
    pages = [SimpleNamespace(page_number=4, text=part + "34\n1,263.00\n2018 2019 2020E",
                             text_blocks=[dict(lines=lines)]),
             SimpleNamespace(page_number=8, text="Other metric: 34", text_blocks=[])]
    reading = Reading(SimpleNamespace(pages=pages, outline=[]), [4, 8])
    partial = dict(originals={"P4.2": reading.by_page[4]["P4.2"], **reading.by_page[8]})
    assert with_positions(reading, partial) is partial
    supplied = dict(originals=reading.by_page[4])
    if first != "34":
        assert with_positions(reading, supplied) is supplied
        return
    axis, = with_positions(reading, supplied)["label_positions"]
    assert axis["page"] == 4
    assert [v[0] for v in axis["numbers_above"]] == ["34", "34", "1,263.00"]
