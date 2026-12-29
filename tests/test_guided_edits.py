"""Edits have to survive an independent review after reassembly."""
import json

import pytest

from adaptive_document_agent.agent.guided.edits import edit_scope, proposed_edit
from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import PageDraft
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_exhibits import TableGateway, financial_paper
from tests.test_guided_report import Gateway, analyse


def sample():
    return PageDraft.model_validate(dict(key="sample", headline="经营现金流下降", display="chart",
        rows=[dict(row="R2", label="其他费用"), dict(row="R4", label="利息")], evidence_note="口径已经核对。",
        points=[dict(label="支出", kind="fact", text="费用有所上升。", references=["P1.1"]),
                dict(label="约束", kind="condition", text="仍须跟踪融资条件。", references=["P2.1"])]))


def test_only_the_union_of_requested_components_is_replaced_even_if_the_author_rewrites_more():
    original = sample().model_dump()
    proposed = sample()
    proposed.headline = "现金流量需要继续观察"
    proposed.points[0].text = "费用增加主要受汇率影响。"
    proposed.points[1].text = "应核对融资期限。"
    proposed.points[1].references = ["P9.2"]
    proposed.rows[0].label = "其他经营开支"
    proposed.rows.reverse()
    allowed = edit_scope([dict(edit_fields=["labels", "headline"]), dict(edit_fields=["point_2"])])
    edited = proposed_edit(proposed, original, allowed)
    assert edited.headline == proposed.headline
    assert edited.points[0].model_dump() == original["points"][0]
    assert edited.points[1].model_dump() == proposed.points[1].model_dump()
    assert [row.row for row in edited.rows] == ["R2", "R4"]
    assert edited.rows[0].label == "其他经营开支"
    assert original == sample().model_dump()
    proposed.rows[0].row = "R7"
    with pytest.raises(ValueError, match="row ID"):
        proposed_edit(proposed, original, ["labels"])
    assert proposed_edit(proposed, original, ["exhibit"]).rows == proposed.rows
    assert proposed_edit(proposed, original, ["points"]).rows == sample().rows
    assert edit_scope([{"edit_fields": ["labels"]}, {"edit_fields": []}]) == ["page"]
    assert edit_scope(None) == ["page"]


def test_three_distinct_explanations_require_all_affected_comments_to_be_editable():
    old = sample().model_dump()
    proposed = sample()
    proposed.points[0].text = "费用变化需要按经营环节核实。"
    added = proposed.points[0].model_copy(update={"label": "费用范围", "text": "分项仅含部门费用。",
                                                  "references": ["P5.2"]})
    proposed.points.append(added)
    both = edit_scope([dict(edit_fields=["point_1"]), dict(edit_fields=["point_2", "labels"])])
    assert proposed_edit(proposed, old, both).points == proposed.points
    assert proposed_edit(proposed, old, ["point_3"]).points[:2] == sample().points
    assert proposed_edit(proposed, old, ["point_3"]).points[2] == added
    with pytest.raises(ValueError, match="exactly 2"):
        proposed_edit(proposed, old, ["point_2"])
    assert proposed_edit(proposed, old, ["labels"]).points == sample().points


def test_chart_label_repair_cannot_drop_an_uncontested_qualification_or_change_its_citations():
    class Labels(TableGateway):
        rejected = False
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            operation = schema.__name__
            if operation == "OutlineCopy" and packet["feedback"]:
                assert packet["section"]["key"] == "investment"
                assert packet["editable_fields"] == ["labels"]
                assert "cash" in packet["other_pages"]
                packet["feedback"] = []
                proxy = [messages[0], dict(content="\n" + json.dumps(packet))]
                answer = super().generate_structured(proxy, schema, **kwargs)
                answer.pages[0].rows[1].label = "经营费用"
                answer.pages[0].points[1].text = "不相关的新说法。"
                answer.pages[0].points[1].references = ["P1.900"]
                return answer
            reply = super().generate_structured(messages, schema, **kwargs)
            if operation == "OutlineSourceReview" and not self.rejected:
                self.rejected = True
                item = next(v for v in reply.verdicts if v.key == "investment")
                item.accepted, item.edit_fields = False, ["labels"]
                item.reason = "Rename the expense only."
            elif operation.endswith("Review") and "changed_fields" in packet:
                assert packet["changed_fields"]["investment"] == ["rows"]
                assert "不相关的新说法" not in str(packet)
                assert ("investment" in packet["last_findings"]) == (operation != "OutlineSourceReview")
                assert len(packet["requested"]) == 16
            return reply

    gateway = Labels()
    result = DocumentOrchestrator(gateway).analyse_pdf(
        financial_paper(), report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    report = result.guided_report
    original = next(p for p in report.history[0]["pages"] if p["key"] == "investment")
    final = next(p for p in report.pages if p.key == "investment")
    assert final.rows[1].label == "经营费用" and final.rows[1].row == original["rows"][1]["row"]
    assert [p.model_dump() for p in final.points] == original["points"]
    assert {r.role for r in report.reviews} == {"decision", "source", "coverage"}


@pytest.mark.parametrize("last_pass", [True, False])
def test_narrowing_final_edits_still_need_all_three_readers_on_every_question(last_pass):
    class Narrow(Gateway):
        passes = 0

        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            if schema.__name__ == "OutlineCopy" and packet["feedback"]:
                packet["feedback"] = []
                proxy = [messages[0], dict(content="\n" + json.dumps(packet))]
                reply = super().generate_structured(proxy, schema, **kwargs)
                reply.pages[0].headline = ["政策许可影响生产", "许可期限影响生产", "用水期限有待核实",
                                           "生产取决于用水许可"][self.passes - 1]
                return reply
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineSourceReview":
                self.passes += 1
                disputed = ["company", "terms", "market", "governance"][:max(0, 5 - self.passes)]
                if self.passes == 5 and not last_pass:
                    disputed = ["company"]
                for entry in reply.verdicts:
                    if entry.key in disputed:
                        entry.accepted = False
                        entry.reason = "Qualify the takeaway."
                        entry.edit_fields = ["headline"]
            return reply

    gateway = Narrow()
    result = analyse(gateway)
    assert is_complete(result) is last_pass, result.failure_details
    assert all(gateway.calls.count(("report", op)) == 5 for op in (
        "OutlineCoverageReview", "OutlineSourceReview", "OutlineDecisionReview"))
    assert len(result.guided_report.history) == 4
    assert bool(result.guided_report.approval) is last_pass
