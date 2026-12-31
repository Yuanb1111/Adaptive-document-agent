"""An edited page can fail validation even when the preceding draft fit."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.point_edit import CommentError, citation_gap
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


@pytest.mark.parametrize("fixable", [True, False])
def test_overflow_with_an_uncited_amount_uses_a_bounded_whole_comment_before_patching(fixable):
    class Editor(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                self.edits += 1
                packet = json.loads(messages[1]["content"].split("\n")[1])
                assert packet["whole_comment"] and packet["editable_fields"] == ["point_2"]
                assert "editable_clauses" not in packet and "replacements" not in schema.model_fields
                assert len(packet["rejected_comment"]["text"]) == outline.POINT_TEXT_LIMIT
                assert "999999" in packet["citation_gap"]["uncited"]
                assert "".join(packet["rejected_clauses"]) == packet["rejected_comment"]["text"]
                assert packet["fit_targets"]["point_2"]["lines"] <= 6
                assert schema.wire_schema()["properties"]["text"]["maxLength"] == outline.POINT_TEXT_LIMIT
                return schema(field="point_2", label="收款", kind="limitation", source_names=[],
                              text="客户付款条件有待核查。" if fixable else "客户须预付999999元。", references=["P1.1"])
            answer = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and answer.pages[0].key == "company":
                text = "核实解约条件" * 51 + "。客户须预付999999元。"
                assert len(text) == outline.POINT_TEXT_LIMIT
                answer.pages[0].points[1].text = text
            if schema.__name__.endswith("Review"):
                for vote in answer.verdicts:
                    vote.finding = "verified"
            return schema.model_validate(answer.model_dump())

    gateway = Editor()
    result = analyse(gateway)
    assert is_complete(result) == fixable, result.failure_details
    assert gateway.edits == (1 if fixable else 3)
    if fixable:
        assert result.guided_report.pages[0].points[0].text == "生产取决于用水许可。"
        require_approved(result)
    else:
        assert not result.guided_report.approval and not result.presentation_plan


def test_citation_gap_keeps_raw_signed_cells_and_never_attaches_a_passage_by_value():
    refs = [f"P7.{i+1}" for i in range(outline.POINT_REFERENCE_LIMIT)]
    point = SimpleNamespace(references=refs.copy(), label="费率3.2%")
    page = SimpleNamespace(points=[point], rows=[SimpleNamespace(row="R5")])
    grid = dict(unit="千元", periods=["上期", "本期*"], note="* 未经审计",
                series=[dict(label="费用", raw=["(2,401)", "—"], values=[-2401, None])])
    error = CommentError("unverified", page, 1, missing=["2401", "3.2%"], grid=grid)
    grids = [dict(header_references=["P9.1"], row_references={"R5": ["P9.2"], "R6": ["P9.3"]}),
             dict(header_references=["P10.1"], row_references={"R7": ["P10.2"]})]
    gap = citation_gap(error, ["当期情况待核对。", "上期费用为2,401千元。"], grids)
    assert gap["free_slots"] == 0
    assert gap["in_label"] == ["3.2%"]
    assert gap["in_clauses"] == [[], ["2401"]]
    assert gap["visible_exhibit"] == dict(grid, series=[dict(label="费用", raw=["(2,401)", "—"])])
    assert gap["exhibit_passages"] == {"R5": dict(header=["P9.1"], cells=["P9.2"])}
    assert point.references == refs


@pytest.mark.parametrize("failure", ["amount", "amount_then_overflow", "one_long", "both_long", "name",
                                     "unresolved", "late_fit", "bad_late_fit", "oversize_revision"])
def test_multi_field_revision_repairs_only_the_failed_parts_of_the_latest_proposal(failure):
    # Even the full-width layout cannot fit this paragraph in six lines.
    long_clause = "核实解约条件" * 52 + "。"
    long_text = "合同可以解除。" + long_clause
    assert len(long_text) == outline.POINT_TEXT_LIMIT

    class Editor(Gateway):
        attempts = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                self.attempts += 1
                data = json.loads(messages[1]["content"].split("\n")[1])
                if failure == "name" and self.attempts > 1:
                    assert data["editable_fields"] == ["point_3"]
                    assert data["rewrite"] == {"clause_1": "Cross Lake的合同可以解除。"}
                    assert set(data["original"]) == {f"P{self.check}.1"}
                    assert "previous" not in data and "feedback" not in data
                    return schema(clause_1="合同可以解除。", source_names=[])
                page = data["previous"]
                fields = data["editable_fields"]
                if self.attempts == 1:
                    assert fields == ["point_2", "point_3"]
                    page["headline"] = "越权更改标题"
                    page["points"][0]["text"] = "越权更改第一段。"
                    page["points"][1]["text"] = "需先核对许可续期条件。"
                    page["points"][2]["references"] = [f"P{self.check}.1"]
                    if failure == "both_long":
                        page["points"][1]["text"] = "核对续期条件" * 48 + "。"
                    page["points"][2]["text"] = (long_text if "long" in failure
                                                else "合同可以解除。需预付7,123元。")
                    if failure == "name":
                        page["points"][2].update(text="Cross Lake的合同可以解除。", source_names=["Cross Lake"])
                    if failure == "oversize_revision":
                        page["points"][2]["text"] = long_text + "签收后仍需核对尾款的结算期限。"
                    return schema(pages=[page])

                assert page["points"][0]["text"] == "生产取决于用水许可。"
                assert "validation_error" in data
                if failure == "oversize_revision":
                    assert data["whole_comment"] and fields == ["point_3"]
                    assert data["rejected_comment"]["text"] == long_text + "签收后仍需核对尾款的结算期限。"
                    assert page["points"][1]["text"] == "需先核对许可续期条件。"
                    assert page["points"][2]["text"] == "客户解约条件尚待核对。"
                    return schema(field="point_3", label="解约", kind="fact", source_names=[],
                                  references=[f"P{self.check}.1"], text="合同可以解除。")
                if "fit_targets" in data:
                    targets = data["fit_targets"]
                    assert data["before_revision"]["points"][2]["text"] == "客户解约条件尚待核对。"
                    assert data["point_changes"] and "earlier_objections" in data
                    assert data["feedback"][0]["reason"] == "核对许可和解约条件。"
                    assert set(targets) == set(fields)
                    assert all(t["lines"] <= 6 and t["aim_characters"] < 264 for t in targets.values())
                    changes = dict(point_3=dict(text="合同可以解除。", references=[f"P{self.check}.1"], additional_names=[]))
                    if failure == "both_long":
                        assert fields == ["point_2", "point_3"]
                        assert sum(t["lines"] for t in targets.values()) <= 10
                        changes["point_2"] = dict(text="需先核对许可续期条件。", references=["P1.1"], additional_names=[])
                    else:
                        assert fields == ["point_3"]
                        assert page["points"][1]["text"] == "需先核对许可续期条件。"
                    if failure == "amount_then_overflow":
                        assert self.attempts == 3
                        assert page["points"][2]["text"] == long_text
                        assert "citation_gap" not in data
                    if failure in {"late_fit", "bad_late_fit"}:
                        assert self.attempts == 5 and "7,123" not in page["points"][2]["text"]
                        assert data["earlier_errors"] and fields == ["point_3"]
                        assert data["fit_evidence"]["point_3"]["citations"] == [f"P{self.check}.1"]
                        if failure == "bad_late_fit":
                            changes["point_3"]["text"] = "又需预付8,888元。"
                    return schema(**changes)
                else:
                    assert data["citation_gap"]["in_clauses"] == [[], ["7123"]]
                    assert "visible_exhibit" not in data["citation_gap"]
                    replacements = [None, None if failure == "unresolved" else ""]
                    if failure == "amount_then_overflow":
                        assert self.attempts == 2
                        assert data["editable_clauses"] == ["合同可以解除。", "需预付7,123元。"]
                        replacements = [None, long_clause]
                    if failure in {"late_fit", "bad_late_fit"}:
                        replacements = [None, None if self.attempts < 4 else long_clause]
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
    journal = []
    gateway.settings = SimpleNamespace(stop_on_first_error=False, _local_receipts=[])
    gateway.record_validation_failure = journal.append
    result = analyse(gateway)
    rejected = journal[0]["pages"][0]
    assert rejected["headline"].endswith("取决于许可证续期")
    assert rejected["points"][0]["text"] == "生产取决于用水许可。"
    if failure == "amount_then_overflow":
        assert journal[1]["pages"][0]["points"][2]["text"] == long_text
    if failure in {"unresolved", "bad_late_fit"}:
        assert gateway.attempts == (4 if failure == "unresolved" else 5)
        assert not is_complete(result) and not result.guided_report.approval
        assert not any(op.endswith("Review") for _, op in gateway.calls)
        return
    assert is_complete(result), result.failure_details
    assert gateway.attempts == {"amount_then_overflow": 3, "late_fit": 5}.get(failure, 2)
    page = result.guided_report.pages[0]
    assert page.headline.endswith("取决于许可证续期")
    assert page.points[2].references == ["P2.1"]
    assert [p.text for p in page.points] == ["生产取决于用水许可。", "需先核对许可续期条件。", "合同可以解除。"]
    assert sum(v.accepted for r in result.guided_report.reviews for v in r.verdicts) == 48
    require_approved(result)
