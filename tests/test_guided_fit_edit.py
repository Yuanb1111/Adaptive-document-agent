"""A measured layout retry still has to preserve the evidence and pass three independent votes."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.fit_edit import LayoutError, shortening_targets
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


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
    assert not shortening_targets(error, "收入", ["page"])
    page.display = "text"
    for p in points:
        p.text = "丙" * 290
    assert not shortening_targets(error, "收入", ["page"])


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
                if not multiple:
                    return schema(field="point_2", replacements=[text], label="付款", kind="limitation",
                                  add_references=[], remove_references=[], source_names=[])
                page = req["previous"]
                page["headline"] = "擅自改写的标题"
                page["points"][0]["text"] = "擅自修改其他段落。"
                page["points"][1]["text"] = text
                page["points"][2]["text"] = "客户是否可以解约仍需核对。"
                return schema(pages=[page])
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                pts = fixture.pages[0].points
                pts[1].text = "待核对客户付款条件" * 28 + "。"
                if multiple:
                    pts.append(pts[1].model_copy(update={"label": "合同", "text": "待核对客户解约条件" * 28 + "。"}))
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
