"""An edited page can fail validation even when the preceding draft fit."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.point_edit import CommentError, citation_gap
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


def test_citation_gap_keeps_raw_signed_cells_and_never_attaches_a_passage_by_value():
    refs = [f"P7.{i+1}" for i in range(outline.POINT_REFERENCE_LIMIT)]
    point = SimpleNamespace(references=refs.copy(), label="费率3.2%")
    page = SimpleNamespace(points=[point])
    grid = dict(unit="千元", periods=["上期", "本期*"], note="* 未经审计",
                series=[dict(label="费用", raw=["(2,401)", "—"], values=[-2401, None])])
    error = CommentError("unverified", page, 1, missing=["2401", "3.2%"], grid=grid)
    gap = citation_gap(error, ["当期情况待核对。", "上期费用为2,401千元。"])
    assert gap["free_slots"] == 0
    assert gap["in_label"] == ["3.2%"]
    assert gap["in_clauses"] == [[], ["2401"]]
    assert gap["visible_exhibit"] == dict(grid, series=[dict(label="费用", raw=["(2,401)", "—"])])
    assert point.references == refs


@pytest.mark.parametrize("failure", ["amount", "one_long", "both_long", "unresolved"])
def test_multi_field_revision_repairs_only_the_failed_parts_of_the_latest_proposal(failure):
    class Editor(Gateway):
        attempts = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                self.attempts += 1
                data = json.loads(messages[1]["content"].split("\n")[1])
                page = data["previous"]
                fields = data["editable_fields"]
                if self.attempts == 1:
                    assert fields == ["point_2", "point_3"]
                    page["headline"] = "越权更改标题"
                    page["points"][0]["text"] = "越权更改第一段。"
                    page["points"][1]["text"] = "需先核对许可续期条件。"
                    page["points"][2]["references"] = [f"P{self.check}.1"]
                    if failure == "both_long":
                        page["points"][1]["text"] = "核对续期条件" * 44 + "。"
                    page["points"][2]["text"] = ("核实解约条件" * 44 + "。" if "long" in failure
                                                else "合同可以解除。需预付7,123元。")
                    return schema(pages=[page])

                assert page["points"][0]["text"] == "生产取决于用水许可。"
                assert "validation_error" in data
                if "long" in failure:
                    targets = data["fit_targets"]
                    assert set(targets) == set(fields)
                    assert all(t["lines"] <= 6 and t["aim_characters"] < 264 for t in targets.values())
                    if failure == "both_long":
                        assert fields == ["point_2", "point_3"]
                        assert sum(t["lines"] for t in targets.values()) <= 10
                        page["points"][0]["text"] = "二次越权改写。"
                        page["points"][1]["text"] = "需先核对许可续期条件。"
                        page["points"][2]["text"] = "合同可以解除。"
                        return schema(pages=[page])
                    replacements = ["合同可以解除。"]
                else:
                    assert data["citation_gap"]["in_clauses"] == [[], ["7123"]]
                    assert "visible_exhibit" not in data["citation_gap"]
                    replacements = [None, None if failure == "unresolved" else ""]
                assert fields == ["point_3"]
                assert page["points"][1]["text"] == "需先核对许可续期条件。"
                return schema(field="point_3", replacements=replacements, label="解约", kind="fact",
                              source_names=[], add_references=[], remove_references=[])

            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                fixture.pages[0].points.append(outline.Point(
                    label="解约", text="客户解约条件尚待核对。", kind="limitation", references=["P1.1"]))
            if schema.__name__ == "OutlineDraftCheck":
                for v in fixture.verdicts:
                    if v.key == "company":
                        v.accepted = False
                        v.edit_fields = ["point_2", "point_3"]
                        v.reason = "核对许可和解约条件。"
                        v.additional_pages = [self.check]
            if schema.__name__.endswith("Review"):
                for v in fixture.verdicts:
                    v.finding = "verified"
            return schema.model_validate(fixture.model_dump())

    gateway = Editor()
    result = analyse(gateway)
    if failure == "unresolved":
        assert gateway.attempts == 4
        assert not is_complete(result) and not result.guided_report.approval
        assert not any(op.endswith("Review") for _, op in gateway.calls)
        return
    assert is_complete(result), result.failure_details
    assert gateway.attempts == 2
    page = result.guided_report.pages[0]
    assert page.headline.endswith("取决于许可证续期")
    assert page.points[2].references == ["P2.1"]
    assert [p.text for p in page.points] == ["生产取决于用水许可。", "需先核对许可续期条件。", "合同可以解除。"]
    assert sum(v.accepted for r in result.guided_report.reviews for v in r.verdicts) == 48
    require_approved(result)
