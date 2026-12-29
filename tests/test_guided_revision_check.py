"""Use the same original evidence to catch lost qualifications, without opening accepted pages."""
import json

from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, analyse


class CorrectionGateway(Gateway):
    def __init__(self, *, outside=False):
        super().__init__(reject=True)
        self.outside = outside
        self.corrections = []

    def generate_structured(self, messages, schema, **kwargs):
        packet = json.loads(messages[1]["content"].split("\n")[1])
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineSourceReview":
            for v in answer.verdicts:
                if not v.accepted:
                    v.edit_fields = ["point_2"]
        if schema.__name__ == "OutlineCopy" and packet["feedback"]:
            self.corrections.append(packet)
            page = answer.pages[0]
            page.headline = "禁止修改的标题"
            page.points[0].text = "不得改写其他段落。"
            page.points[1].text = ("合同条款仍待核实。" if len(self.corrections) == 1 else
                                   "客户可以取消合同，订单能否转化为收入仍需核实。")
        if schema.__name__ == "OutlineRevisionCheck":
            assert set(packet["requested"]) == {"company"}
            assert set(packet["other_pages"]).isdisjoint({"company", "thesis", "decision"})
            issue = packet["requested"]["company"]
            assert issue["editable_fields"] == ["point_2"]
            assert issue["before"]["point_references"][1] == ["P1.1"]
            assert issue["after"]["point_references"][1] == ["P2.1"]
            assert "Paper Mill" in packet["originals"]["P1.1"]
            assert "cancellable" in packet["originals"]["P2.1"]
            assert "禁止修改的标题" not in str(issue)
            verdict, = answer.verdicts
            verdict.accepted = False
            verdict.reason = "P2.1 provides a cancellation right, not just an uncertainty."
            verdict.edit_fields = ["page"]
            verdict.additional_pages = [3] if self.outside else [2]
        return answer


def test_correction_check_cannot_expand_scope_or_replace_any_of_three_readers():
    gw = CorrectionGateway()
    result = analyse(gw)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    original = next(p for p in report.history[0]["pages"] if p["key"] == "company")
    check = report.history[0]["revision_check"]
    assert check["pages"][0]["points"][1]["text"] == "合同条款仍待核实。"
    assert not check["verdicts"][0]["accepted"]
    first, second = gw.corrections
    assert first["editable_fields"] == second["editable_fields"] == ["point_2"]
    assert second["revision_checks"]["before_first_edit"] == original
    assert [v["role"] for v in second["feedback"]] == ["source", "author"]
    assert report.pages[0].points[1].text.startswith("客户可以取消合同")
    assert report.pages[0].points[0].model_dump() == original["points"][0]
    assert report.pages[0].headline == original["headline"]
    assert gw.calls.count(("report", "OutlineRevisionCheck")) == 1
    for operation in ("OutlineCoverageReview", "OutlineSourceReview", "OutlineDecisionReview"):
        assert gw.calls.count(("report", operation)) == 2
    # Editing the archived intermediate evidence breaks the publication binding.
    check["pages"][0]["points"][1]["text"] = "改写记录"
    assert not is_complete(result)


def test_correction_check_cannot_request_an_unscanned_source_or_open_new_questions():
    gw = CorrectionGateway(outside=True)
    result = analyse(gw)
    assert not is_complete(result) and not result.guided_report.approval
    assert len(gw.corrections) == 1
    assert "scanned scope" in result.failure_details["message"]
    assert gw.calls.count(("report", "OutlineSourceReview")) == 1


def test_clean_first_pass_uses_no_added_model_calls():
    gw = Gateway()
    assert is_complete(analyse(gw))
    assert all(op != "OutlineRevisionCheck" for _, op in gw.calls)
