"""Edits have to survive an independent review after reassembly."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.edits import edit_scope, proposed_edit
from adaptive_document_agent.agent.guided.review import _final_edit_warranted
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


def test_scoped_copy_edit_cannot_redraft_every_comment_or_choose_new_rows():
    from adaptive_document_agent.agent.guided.edits import scoped_copy_edit
    previous = sample().model_dump()
    for fields in (["point_2"], ["labels"], ["headline", "point_1"]):
        assert scoped_copy_edit(previous, fields)
        assert not scoped_copy_edit(None, fields)
    for fields in ([], ["page"], ["points"], ["exhibit", "point_1"], ["point_1", "point_2"],
                   ["point_3"], ["other"]):
        assert not scoped_copy_edit(previous, fields)


def test_editing_budget_reserves_space_for_locked_copy_without_mutating_it():
    from adaptive_document_agent.agent.guided.edits import revision_layout
    original = sample().model_dump()
    original["display"] = "text"
    original["rows"] = []
    original["points"][0]["text"] = "具体费用须逐项确认。" * 15
    layout = revision_layout(original, ["point_2"])
    assert layout["previous_lines"][0] == 4
    assert layout["max_lines_per_point"] == [6, 6]
    assert layout["shared_lines_for_editable_points"] == 8
    assert set(layout["paragraph_guidance"]) == {"point_2"}
    hint = layout["paragraph_guidance"]["point_2"]
    assert hint["current_characters"] == len(original["points"][1]["text"])
    assert hint["aim_lines"] == 3
    assert "paragraph_guidance" not in revision_layout(original, ["labels"])
    assert revision_layout(sample().model_dump(), ["labels"])["shared_lines_for_editable_points"] == 0
    assert revision_layout(sample().model_dump(), ["points"])["shared_lines_for_editable_points"] == 10
    assert original["points"][0]["text"] == "具体费用须逐项确认。" * 15


def test_copy_estimates_account_for_script_and_never_assign_spare_lines_twice():
    from adaptive_document_agent.agent.guided.edits import revision_layout
    from adaptive_document_agent.services.guided_typography import revision_characters

    assert revision_characters("交付费用", 6, 3) < revision_characters("费用12,500", 6, 3)
    page = sample().model_dump()
    info = revision_layout(page, ["points"])
    goals = info["paragraph_guidance"]
    assert [p["aim_lines"] for p in goals.values()] == info["previous_lines"]
    assert sum(p["aim_lines"] for p in goals.values()) <= info["shared_lines_for_editable_points"]


def test_chart_label_repair_cannot_drop_an_uncontested_qualification_or_change_its_citations():
    class Labels(TableGateway):
        rejected = False
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[1]["content"].split("\n")[1])
            operation = schema.__name__
            if operation == "OutlineCopyEdit" and packet["feedback"]:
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
            if schema.__name__ == "OutlineCopyEdit" and packet["feedback"]:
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


@pytest.mark.parametrize("older,previous,now,digest,expected", [
    ("abcdef", "abcd", "abc", "v4", True),
    ("abcde", "abcd", "abcf", "v4", True),
    ("abcde", "abcd", "abcd", "v4", False),
    ("abcd", "abcf", "abde", "v4", False),
    ("abcdefg", "abcdef", "abcde", "v4", False),
    ("abcd", "abc", "ab", "v2", False),
    ("abc", "ab", "abc", "v4", False),
])
def test_late_corrections_require_a_new_version_and_measurable_progress(older, previous, now, digest, expected):
    history = [dict(reviews=[dict(digest=f"v{i}")], repair_keys=list(keys))
               for i, keys in enumerate(["abcdefgh", older, previous], 1)]
    report = SimpleNamespace(outline=load_outline("investment-review"), history=history,
                             reviews=[SimpleNamespace(digest=digest)])
    assert _final_edit_warranted(report, dict.fromkeys(now)) is expected


def test_progress_across_more_pages_requires_two_declines_and_locked_content():
    def step(keys, counts, digest):
        return dict(repair_keys=list(keys), reviews=[
            dict(digest=digest, verdicts=[dict(key=k, accepted=j >= n) for k, n in zip(keys, counts, strict=True)])
            for j in range(3)])

    report = SimpleNamespace(
        outline=load_outline("investment-review"),
        history=[step("abcde", [1, 2, 3, 2, 1], "v1"), step("abcd", [1, 2, 2, 2], "v2")],
        reviews=[SimpleNamespace(digest="v3")],
        pages=[sample().model_copy(update={"key": key}) for key in "abcdefgh"])
    objection = dict(edit_fields=["point_1"])
    feedback = {k: [objection] for k in "abcef"}
    assert _final_edit_warranted(report, feedback)
    for fields in ([], ["page"], ["exhibit"], ["point_1", "point_2"], ["point_3"]):
        assert not _final_edit_warranted(report, dict(feedback, a=[dict(edit_fields=fields)]))
    assert not _final_edit_warranted(report, dict(feedback, g=[objection]))
    assert not _final_edit_warranted(report, dict(feedback, a=[objection] * 3))
    assert not _final_edit_warranted(report, {k: [objection] for k in "abcde"})
    report.reviews[0].digest = "v1"
    assert not _final_edit_warranted(report, feedback)
    report.reviews[0].digest = "v3"
    report.history[0] = step("abcd", [1, 1, 1, 1], "early")
    assert not _final_edit_warranted(report, feedback)


def test_larger_scoped_repair_needs_three_consecutive_declines_in_both_counts():
    def step(count, digest, extra=0):
        keys = list("abcdefghijk"[:count])
        votes = [dict(key=k, accepted=False) for k in keys]
        return dict(repair_keys=keys, reviews=[dict(digest=digest, verdicts=votes + votes[:extra])])

    report = SimpleNamespace(
        outline=load_outline("investment-review"),
        history=[step(9, "v1"), step(8, "v2"), step(7, "v3")],
        reviews=[SimpleNamespace(digest="v4")],
        pages=[sample().model_copy(update={"key": key}) for key in "abcdefghijk"])
    objection = dict(edit_fields=["point_1"])
    feedback = {k: [objection] for k in "abcdef"}
    assert _final_edit_warranted(report, feedback)
    assert not _final_edit_warranted(report, dict(feedback, a=[dict(edit_fields=["exhibit"])]))
    assert not _final_edit_warranted(report, dict(feedback, a=[objection, objection]))
    report.history[0] = step(8, "v1", extra=2)
    assert not _final_edit_warranted(report, feedback)
    report.history = [step(11, "v1"), step(10, "v2"), step(9, "v3")]
    assert _final_edit_warranted(report, {k: [objection] for k in "abcdefgh"})
    assert not _final_edit_warranted(report, {k: [objection] for k in "abcdefghi"})
