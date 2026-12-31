"""Use the same original evidence to catch lost qualifications, without opening accepted pages."""
import json

from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.agent.guided.change_trace import point_changes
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
        if schema.__name__ == "OutlineCopyEdit" and packet["feedback"]:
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
            trace = issue["point_changes"]
            assert set(trace) == {"point_2"}
            assert trace["point_2"]["withdrawn"] == ["P1.1"]
            assert trace["point_2"]["added"] == ["P2.1"]
            assert trace["point_2"]["wording"]
            assert "withdrawn reference" in messages[0]["content"]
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
    assert second["revision_checks"]["point_changes"]["point_2"]["withdrawn"] == ["P1.1"]
    assert [v["role"] for v in second["feedback"]] == ["source", "author"]
    assert report.pages[0].points[1].text.startswith("客户可以取消合同")
    assert report.pages[0].points[0].model_dump() == original["points"][0]
    assert report.pages[0].headline == original["headline"]
    assert gw.calls.count(("report", "OutlineRevisionCheck")) == 1
    assert gw.calls.count(("report", "OutlineCopyEdit")) == 2
    for operation in ("OutlineCoverageReview", "OutlineSourceReview", "OutlineDecisionReview"):
        assert gw.calls.count(("report", operation)) == 2
    # Editing the archived intermediate evidence breaks the publication binding.
    check["pages"][0]["points"][1]["text"] = "改写记录"
    assert not is_complete(result)


def test_recheck_can_lock_the_already_corrected_fields_without_discarding_reader_feedback():
    class Editor(Gateway):
        edits = 0

        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            if schema.__name__ == "OutlineCopyEdit":
                self.edits += 1
                page = packet["previous"]
                if self.edits == 1:
                    assert packet["editable_fields"] == ["headline", "point_2"]
                    page["headline"] = "合同解除可能影响回款"
                    page["points"][1]["text"] = "合同关系仍需核对。"
                else:
                    assert packet["editable_fields"] == ["point_2"]
                    assert packet["feedback"][0]["edit_fields"] == ["headline", "point_2"]
                    assert packet["remaining_objection"] == "合同解除条件未保留。"
                    assert page["headline"] == "合同解除可能影响回款"
                    page["headline"] = "不能改写已修订的标题"
                    page["points"][1].update(text="客户可以取消合同，需核实回款。", references=["P2.1"])
                return schema(pages=[page])
            answer = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineSourceReview":
                for vote in answer.verdicts:
                    if not vote.accepted:
                        vote.edit_fields = ["headline", "point_2"]
            if schema.__name__ == "OutlineRevisionCheck":
                assert packet["requested"]["company"]["editable_fields"] == ["headline", "point_2"]
                vote, = answer.verdicts
                vote.accepted = False
                vote.reason = "合同解除条件未保留。"
                vote.edit_fields = ["point_2"]
            return answer

    gateway = Editor(reject=True)
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    assert gateway.edits == 2 and report.pages[0].headline == "合同解除可能影响回款"
    assert report.pages[0].points[1].references == ["P2.1"]
    assert sum(v.accepted for r in report.reviews for v in r.verdicts) == 48


def test_trace_shows_removed_qualifier_and_unit_without_deciding_which_version_is_true():
    original = dict(points=[dict(text="公司预计本年年费为人民币四万元。", references=["P7.1", "P7.2"])])
    changed = dict(points=[dict(text="本年年费为人民币四万。", references=["P7.2"])])
    trace = point_changes(original, changed)["point_1"]
    assert [v["removed"] for v in trace["wording"]] == ["公司预计", "元"]
    assert trace["withdrawn"] == ["P7.1"] and trace["added"] == []
    assert point_changes(original, original) == {}
    changed["points"].append(dict(text="新收费表适用范围。", references=["P9.1"]))
    assert point_changes(original, changed) == dict(redistributed=True, withdrawn=["P7.1"], added=["P9.1"])
    assert original["points"][0]["references"] == ["P7.1", "P7.2"]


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


def test_first_editorial_rewrite_cannot_displace_an_existing_answer_before_decisions():
    class FirstEdit(Gateway):
        count = 0

        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            result = super().generate_structured(messages, schema, **kwargs)
            op = schema.__name__
            if op == "OutlineDraftCheck":
                v = next(v for v in result.verdicts if v.key == "company")
                v.accepted, v.reason, v.edit_fields = False, "补充合同条件 P2.1", ["point_2"]
            if op == "OutlineCopyEdit":
                self.count += 1
                assert packet["editable_fields"] == ["point_2"]
                if self.count == 2:
                    checks = packet["revision_checks"]
                    assert checks["before_first_edit"]["points"][1]["references"] == ["P1.1"]
                    assert checks["point_changes"]["point_2"]["withdrawn"] == ["P1.1"]
                    assert len(packet["feedback"]) == 2
                    pt = result.pages[0].points[1]
                    pt.references = ["P1.1", "P2.1"]
                    pt.text = "完整财务表现尚待核实，且客户可以取消合同。"
            if op == "OutlineRevisionCheck":
                assert list(packet["requested"]) == ["company"]
                item = packet["requested"]["company"]
                assert item["editable_fields"] == ["point_2"]
                assert item["before"]["point_references"][1] == ["P1.1"]
                assert item["after"]["point_references"][1] == ["P2.1"]
                assert "P1.1" in packet["originals"] and "P2.1" in packet["originals"]
                result.verdicts[0].accepted = False
                result.verdicts[0].reason = "保留原本的财务口径限制。"
                result.verdicts[0].edit_fields = ["page"]
            if op in {"OutlineSynthesis", "OutlineConclusion"}:
                company = next(x for x in packet["other_pages"] if x["key"] == "company")
                assert company["points"][1]["references"] == ["P1.1", "P2.1"]
            return result

    gateway = FirstEdit()
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    assert gateway.count == 2 and not report.history
    assert gateway.calls.count(("report", "OutlineRevisionCheck")) == 1
    assert len(report.reviews) == 3 and all(len(r.verdicts) == 16 for r in report.reviews)
    assert report.draft_revision.pages[0].points[1].references == ["P2.1"]
    assert not report.draft_revision.verdicts[0].accepted
    report.draft_revision.verdicts[0].reason = "改动记录"
    assert not is_complete(result)
