"""A measured layout retry still has to preserve the evidence and pass three independent votes."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.fit_edit import (
    LayoutError, assemble_fit, fit_evidence, fit_feedback, fit_schema, shortening_targets,
)
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.guided_typography import exhibit_layout
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


def test_failed_fit_remeasures_changed_text_without_narrowing_comments_that_fit():
    targets = dict(point_1=dict(width=6.0, lines=2, aim_characters=50),
                   point_3=dict(width=6.0, lines=2, aim_characters=50))
    packet = dict(fit_targets=targets)
    answer = SimpleNamespace(model_dump=lambda: dict(
        point_1=dict(text="客户可解除合同。"), point_3=dict(text="核实交付条件。" * 9)))
    assert not fit_feedback(packet, answer, ValueError("bad citation"))
    info = fit_feedback(packet, answer, LayoutError("overfull", None, None))["measured_fit"]
    assert set(info) == set(targets)
    assert info["point_1"]["lines"] == 1 and "aim_characters" not in info["point_1"]
    assert info["point_3"]["lines"] == 3 and info["point_3"]["limit"] == 2
    assert info["point_3"]["aim_characters"] < targets["point_3"]["aim_characters"] == 50
    assert "reduce_by_characters" not in info["point_1"]
    assert info["point_3"]["reduce_by_characters"] == info["point_3"]["characters"] - info["point_3"]["aim_characters"]


def test_shortening_cannot_return_to_a_converted_number_in_a_review_suggestion():
    original = outline.Point(label="租赁", text="年度支出人民币12,340,000元。另需核对期限与折现假设。",
                             kind="fact", references=["P2.1", "P2.2", "P3.1"])
    other = outline.Point(label="存货", text="未售商品可变现价值待核实。", kind="limitation", references=["P8.2"])
    page = outline.PageDraft(key="expenses", points=[original, other], rows=[], display="text",
                             headline="支出先于回款", evidence_note="以原表为准。")
    targets = dict(point_1=dict(lines=1, width=6.5, aim_characters=24))
    hints = fit_evidence(page, targets)["point_1"]
    assert hints["number_literals"] == ["12,340,000"]
    schema = fit_schema(page, targets)
    for wrong in ("年度支出人民币12,340千元。", "年度支出人民币12,340,000元，增幅8%。"):
        with pytest.raises(ValueError, match="new number"):
            assemble_fit(page, targets, schema(point_1=dict(text=wrong, additional_names=[])))
    literal = "年度支出人民币12,340,000元。"
    amended = assemble_fit(page, targets, schema(point_1=dict(text=literal, additional_names=[])))
    assert amended.points[0].text == literal and amended.points[0].references == original.references
    assert amended.points[1] == other


def test_multi_passage_fit_keeps_the_header_with_the_amount_and_complete_calendar_label():
    from adaptive_document_agent.agent.guided.draft_schema import evidence_edit_contract
    from adaptive_document_agent.services.llm.sponsored import LUNA, route
    first = "2025年3月31日的结余为4.5万元。"
    second = "仍需逐笔核验收款情况。"
    refs = ["P8.1", "P8.3", "P9.2"]
    original = outline.Point(label="回款", text=first + second, kind="fact", references=refs)
    other = outline.Point(label="限制", text="验收条件仍待确认。", kind="limitation", references=["P9.1"])
    page = outline.PageDraft(key="recovery", points=[original, other], rows=[], display="text",
                             headline="周期受验收约束", evidence_note="账龄表见附注。")
    targets = dict(point_1=dict(lines=1, width=6.0, aim_characters=20))
    source = fit_evidence(page, targets)["point_1"]
    assert source["dates"] == ["2025年3月31日"] and source["citations"] == refs
    assert set(source["whole_sentence_options"]) == {first, second}
    response = fit_schema(page, targets)
    packet = dict(previous=page.model_dump(), editable_fields=["point_1"])
    contract = evidence_edit_contract(response, packet)
    assert contract.__name__ == "OutlineEvidenceEdit" and route("report", contract.__name__) == LUNA
    assert contract.wire_schema()["properties"] == response.wire_schema()["properties"]
    assert evidence_edit_contract(response, dict(packet, editable_fields=["point_2"])) is response
    assert evidence_edit_contract(response, dict(packet, editable_fields=["headline"])) is response
    packet["previous"]["points"][0]["references"] = [refs[0], refs[1], refs[0]]
    assert evidence_edit_contract(response, packet) is response
    with pytest.raises(ValueError):
        response(point_1=dict(text=first, references=refs[1:], additional_names=[]))
    repeated = response(point_1=dict(text=original.text, additional_names=[]))
    with pytest.raises(ValueError, match="unchanged"):
        assemble_fit(page, targets, repeated)
    changed = assemble_fit(page, targets, contract(point_1=dict(text=first, additional_names=[])))
    assert changed.points[0] == original.model_copy(update={"text": first})
    assert changed.points[1] == other and page.points[0].text == first + second


def test_fit_response_only_accepts_the_open_fields_with_their_own_size_and_sources():
    points = [outline.Point(label=label, text="该项在交货时结算。" * n, kind="fact", references=[f"P{n}.1"])
              for label, n in zip(("首批货品的验收条件", "次期", "末期"), (19, 33, 20), strict=True)]
    page = outline.PageDraft(key="collection", points=points, rows=[], display="text",
                             headline="货款分期结算", evidence_note="按合同列示。")
    original = page.model_dump()
    targets = shortening_targets(LayoutError("too long", page, None), "交货", ["points"])
    assert len(targets) == 2
    contract = fit_schema(page, targets)
    wire = contract.wire_schema()
    assert set(wire["properties"]) == set(targets)
    patch = {}
    for key, target in targets.items():
        i = int(key[-1]) - 1
        assert wire["$defs"][f"ShortComment{i+1}"]["properties"]["text"]["maxLength"] == target["aim_characters"]
        patch[key] = dict(text="交货时结算。", references=points[i].references, additional_names=[])
    for key in targets:
        point = points[int(key[-1]) - 1]
        for violation in (dict(text=point.text), dict(text="句子未写完，"), dict(text="正文\n不换行。"),
                          dict(references=["P99.1"]), dict(references=[]),
                          dict(label="越权"), dict(kind="limitation")):
            with pytest.raises(ValueError):
                contract.model_validate({**patch, key: {**patch[key], **violation}})
    with pytest.raises(ValueError):
        contract.model_validate(dict(patch, headline="更改标题"))
    result = assemble_fit(page, targets, contract.model_validate(patch))
    assert page.model_dump() == original
    for i, point in enumerate(result.points, 1):
        if f"point_{i}" not in targets:
            assert point == points[i-1]
        else:
            assert point == points[i-1].model_copy(update=dict(text="交货时结算。"))


def test_name_and_overflow_on_different_paragraphs_share_the_four_attempts():
    class Writer(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                req = json.loads(messages[1]["content"].split("\n")[1])
                self.edits += 1
                if self.edits == 1:
                    assert req["rewrite"] == {"clause_1": "Paper Mill Production的许可待确认。"}
                    return schema(clause_1="许可仍待确认。", source_names=[])
                assert set(req["fit_targets"]) == {"point_1", "point_3"}
                assert req["previous"]["points"][1]["text"].startswith("许可仍待确认。")
                assert any("Paper Mill Production" in error for error in req["earlier_errors"])
                # Removing a declaration cannot bypass a visible unsupported spelling,
                # and a new declaration still needs the point's own original source.
                new = ["River Plant"] if self.edits == 2 else []
                first = "River Plant依赖许可。" if new else "Paper Mill依赖许可。"
                return schema(point_1=dict(text=first, references=["P1.1"], additional_names=new),
                              point_3=dict(text="原料供应仍需核实。", references=["P1.1"], additional_names=[]))
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                points = fixture.pages[0].points
                # Still require 5+4+5 lines after the name edit, even in the widest column.
                points[0].text = "Paper Mill的生产依靠许可。" + "核对续期" * 51 + "。"
                points[0].source_names = ["Paper Mill"]
                points[1].text = "Paper Mill Production的许可待确认。" + "核对期限" * 40 + "。"
                points[1].source_names = ["Paper Mill Production"]
                points.append(outline.Point(kind="limitation", label="供应", references=["P1.1"],
                    text="Paper Mill的原料供应待核实。" + "核对原料" * 51 + "。", source_names=["Paper Mill"]))
            if schema.__name__.endswith("Review"):
                for vote in fixture.verdicts:
                    vote.finding = "verified"
                    if schema.__name__ == "OutlineSourceReview" and vote.key == "company":
                        vote.checked_names = ["Paper Mill"]
            return schema.model_validate(fixture.model_dump())

    gateway = Writer()
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert gateway.edits == 3 and gateway.writes.count("company") == 1
    points = result.guided_report.pages[0].points
    assert [p.source_names for p in points] == [["Paper Mill"], [], []]
    assert points[1].text == "许可仍待确认。" + "核对期限" * 40 + "。"
    require_approved(result)


def test_compact_plan_needs_an_unchanged_comment_and_a_table_that_actually_fits():
    points = [SimpleNamespace(text="甲"*96, label="交付"), SimpleNamespace(text="乙"*158, label="限制"),
              SimpleNamespace(text="丙"*246, label="付款")]
    page = SimpleNamespace(display="table", points=points, headline="比较期间的收入和成本")
    grid = dict(unit="元", periods=["本年", "上年"], note="", series=[dict(label="收入", raw=["12", "9"])])
    error = LayoutError("too long", page, grid)
    targets = shortening_targets(error, "收入", ["page"])
    assert {k: t["lines"] for k, t in targets.items()} == {"point_2": 3, "point_3": 4}
    assert not shortening_targets(error, "收入", ["point_2"])
    assert not shortening_targets(error, "收入" * 24, ["page"])
    grid["periods"][0] = "金额列需要换行" * 5
    assert not shortening_targets(error, "收入", ["page"])
    page.display = "chart"
    error.grid = dict(periods=["甲", "乙", "丙", "丁"], series=[{}, {}, {}])
    assert not shortening_targets(error, "收入", ["page"])
    page.display = "text"
    for p in points:
        p.text = "丙" * 290
    assert not shortening_targets(error, "收入", ["page"])


@pytest.mark.parametrize("lengths,columns,editable,expected", [
    ((60, 133, 92), 4, ["point_2"], {"point_2": 5}),
    ((90, 130, 165), 2, ["point_2"], {"point_2": 5}),
    ((130, 130, 115), 3, ["points"], {"point_1": 5, "point_2": 5}),
    ((50, 230), 4, ["point_2"], {"point_2": 7}),
])
def test_chart_plan_matches_actual_frame_and_preserves_all_locked_text(lengths, columns, editable, expected):
    points = [SimpleNamespace(text="甲"*n, label="核对") for n in lengths]
    page = SimpleNamespace(display="chart", headline="交付与现金流", points=points)
    grid = dict(periods=list(range(columns)), series=[{}, {}, {}])
    error = LayoutError("too long", page, grid)
    options = dict(title="经营情况", headline=page.headline, chart_labels=3 * columns, last_label=points[-1].label)
    assert not exhibit_layout([p.text for p in points], "chart", **options).fits
    targets = shortening_targets(error, options["title"], editable)
    assert {key: t["lines"] for key, t in targets.items()} == expected
    assert not shortening_targets(error, options["title"], ["labels"])
    revised = ["乙"*targets[f"point_{i}"]["aim_characters"] if f"point_{i}" in targets else p.text
               for i, p in enumerate(points, 1)]
    layout = exhibit_layout(revised, "chart", **options)
    assert layout.fits and (columns < 4 or not layout.below)
    assert [p.text for p in points] == ["甲"*n for n in lengths]
    if len(points) == 3 and columns == 2:
        assert layout.below
        error.grid = dict(grid, periods=list(range(4)))
        assert not shortening_targets(error, options["title"], editable)
        error.grid = grid
        assert not shortening_targets(error, "标题需要分成多行" * 6, editable)


@pytest.mark.parametrize("multiple", [False, True])
def test_long_draft_keeps_the_unchanged_paragraph_and_rejects_uncited_new_figures(multiple):
    class Writer(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert "fit_targets" in messages[0]["content"]
                assert req["editable_fields"] == (["point_2", "point_3"] if multiple else ["point_2"])
                assert all(t["aim_characters"] < 250 for t in req["fit_targets"].values())
                self.edits += 1
                text = "需要预付1234567元。" if self.edits == 1 else "合同的实际回款条件尚待核实。"
                assert set(schema.model_fields) == set(req["editable_fields"])
                changes = dict(point_2=dict(text=text, references=["P1.1"], additional_names=[]))
                if multiple:
                    changes["point_3"] = dict(text="客户是否可以解约仍需核对。", references=["P1.1"], additional_names=[])
                return schema(**changes)
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                pts = fixture.pages[0].points
                pts[1].text = "待核对客户付款条件" * 32 + "。"
                if multiple:
                    pts.append(pts[1].model_copy(update={"label": "合同", "text": "待核对客户解约条件" * 32 + "。"}))
            if schema.__name__.endswith("Review"):
                for v in fixture.verdicts:
                    v.finding = "verified"
            return schema.model_validate(fixture.model_dump())

    gw = Writer()
    result = analyse(gw)
    assert is_complete(result), result.failure_details
    assert gw.edits == 2 and gw.writes.count("company") == 1
    page = result.guided_report.pages[0]
    assert page.headline.endswith("取决于许可证续期")
    assert page.points[0].text == "生产取决于用水许可。"
    assert page.points[1].text == "合同的实际回款条件尚待核实。"
    assert all(p.references == ["P1.1"] for p in page.points)
    assert sum(v.accepted for r in result.guided_report.reviews for v in r.verdicts) == 48
    require_approved(result)
