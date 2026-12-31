"""Readers see the complete signed draft, including row-specific exceptions and sibling context."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.reading import byte_size, encoded
from adaptive_document_agent.agent.guided.review import _review_inputs
from adaptive_document_agent.agent.guided.review_material import marked_columns, review_copy


def test_year_and_interim_with_same_year_keep_their_separate_physical_marker():
    periods = ["FY2023", "6M2023", "6M2024"]
    axis = dict(period_center_x_pt=dict(zip(periods, [120., 240., 360.], strict=True)),
                printed_markers=[dict(period="6M2023", text="(Unaudited)", center_x_pt=240.2)])
    source = dict(periods=periods, audit_alignment=axis)
    sample = dict(visible=dict(grid=dict(periods=["2023年", "2023年上半年*", "2024年上半年"])),
                  exhibits=[source, deepcopy(source)])
    raw = deepcopy(sample)
    columns = marked_columns(sample)
    assert sample == raw
    assert [c["printed"] for c in columns] == [[], [("(Unaudited)", 240.2)], []]
    assert columns[1]["visible"] == "2023年上半年*" and columns[1]["year_x"] == 240.
    sample["visible"]["grid"]["periods"].reverse()
    assert marked_columns(sample)[0]["visible"] == "2024年上半年"
    sample["exhibits"][1]["periods"].reverse()
    assert not marked_columns(sample)
    sample["exhibits"] = [source]
    sample["visible"]["grid"]["periods"].pop()
    assert not marked_columns(sample)


def _page():
    shown = dict(headline="订单增长", display="table",
                 points=[dict(label=title, text=text * 8) for title, text in
                         (("范围", "两项服务在不同期间确认收入。"), ("限制", "尚需验证实际回款。"))])
    proposal = dict(key="orders", headline=shown["headline"], display=shown["display"],
                    points=[dict(**p, kind="fact", references=[f"P5.{i}"])
                            for i, p in enumerate(shown["points"], 1)],
                    rows=[dict(row="D3", label="销售"), dict(row="D4", label="回款")],
                    evidence_note="原表列示不同期间")
    header = dict(page=5, table="t3", periods=["FY2020", "FY2021"], header_references=["P5.1"],
                  printed_header="Original\ncolumn header", header_span=[11, 35],
                  audit_alignment=[dict(column=3, x=32.24)], unit="RMB thousands")
    rows = [dict(**header, row="D3", label="销售", raw=["—", "34"], printed_row="Sales — 34",
                 assurance=["unknown", "unaudited"], table_only=True),
            dict(**header, row="D4", label="回款", raw=["(3)", "34"], printed_row="Cash (3) 34",
                 assurance=["unknown", "unknown"])]
    return dict(proposal=proposal, visible=shown, exhibits=rows, pdf=[5])


def test_wire_copy_round_trips_without_collapsing_row_or_passage_differences():
    original = _page()
    saved = deepcopy(original)
    wire = review_copy(original)
    assert byte_size(wire) < byte_size(original)
    assert wire["exhibit_header"]["audit_alignment"] == saved["exhibits"][0]["audit_alignment"]
    assert "assurance" not in wire["exhibit_header"]
    assert "table_only" in wire["exhibits"][0] and "table_only" not in wire["exhibits"][1]
    assert [p["references"] for p in wire["proposal"]["points"]] == [["P5.1"], ["P5.2"]]
    assert wire["visible"] == saved["visible"]
    assert original == saved
    restored = deepcopy(wire)
    page, visible = restored["proposal"], restored["visible"]
    page.update(headline=visible["headline"], display=visible["display"])
    page["points"] = [dict(**p, **shown) for p, shown in zip(page["points"], visible["points"], strict=True)]
    shared = restored.pop("exhibit_header")
    restored["exhibits"] = [dict(**shared, **e) for e in restored["exhibits"]]
    assert encoded(restored) == encoded(original)


@pytest.mark.parametrize("mismatch", ["headline", "display", "label", "text", "count"])
def test_review_projection_never_silently_hides_different_visible_copy(mismatch):
    page = _page()
    if mismatch == "count":
        page["visible"]["points"].pop()
    elif mismatch in ("text", "label"):
        page["visible"]["points"][1][mismatch] = "different"
    else:
        page["visible"][mismatch] = "different"
    with pytest.raises(ValueError):
        review_copy(page)


def test_an_unshared_header_is_left_at_the_row_and_directory_is_unchanged():
    directory = {"pdf": [], "visible": {"directory": [["经营", "4–5"]]}}
    assert review_copy(directory) == directory
    page = _page()
    page["exhibits"][1]["header_references"] = []
    page["exhibits"][1].pop("audit_alignment")
    packet = review_copy(page)
    assert not {"header_references", "audit_alignment"}.intersection(packet["exhibit_header"])
    assert packet["exhibits"][1]["header_references"] == []
    assert "audit_alignment" in packet["exhibits"][0]
    assert "audit_alignment" not in packet["exhibits"][1]


@pytest.mark.parametrize("missing", [None, "header_references", "row_references"])
def test_coverage_reads_prose_and_separate_table_passages_on_the_same_page(missing):
    page = _page()
    page["section"] = {"title": "Orders"}
    for i, row in enumerate(page["exhibits"], 4):
        row.update(header_references=["P5.3"], row_references=[f"P5.{i}"])
    if missing:
        page["exhibits"][1][missing] = []
    report = SimpleNamespace(outline=SimpleNamespace(audience="readers"), history=[], routes=[], leads=[],
                             identity=SimpleNamespace(references=[]),
                             pages=[SimpleNamespace(points=[SimpleNamespace(references=["P5.1", "P5.2"])])])
    result = SimpleNamespace(guided_report=report, profile=SimpleNamespace(analysis_focus="contracts"))
    source = {f"P5.{i}": text for i, text in enumerate(
        ("First claim", "Second claim", "Header", "Orders", "Cash", "Unrelated"), 1)}
    reading = SimpleNamespace(passages={k: SimpleNamespace(page=5, text=text) for k, text in source.items()},
                              packet=lambda pages: [dict(page=n, passages=source) for n in pages])
    [(packet, selected)] = _review_inputs("coverage", result, {"orders": page}, reading)
    assert selected == {5}
    if missing:
        assert packet["originals"] == {}
        assert packet["exhibit_pages"] == [dict(page=5, passages=source)]
    else:
        assert packet["originals"] == {key: value for key, value in source.items() if key != "P5.6"}
        assert packet["exhibit_pages"] == []
