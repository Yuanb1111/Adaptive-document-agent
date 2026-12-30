"""A local edit must survive the same citation, layout and three-reader gates as a full page."""
from copy import deepcopy
import json

import pytest

from adaptive_document_agent.agent.guided.point_edit import assemble_point, editable_clauses, point_schema
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_draft_schema import draft, packet
from tests.test_guided_report import Gateway, analyse


def editing():
    req = dict(packet("contracts"), previous=draft(), editable_fields=["point_2"])
    req["previous"]["points"][1]["text"] = "验收之后方可收款。定金为2.8万元；还需核对账期。"
    req["editable_clauses"] = editable_clauses(req)
    return req


def patch():
    return dict(field="point_2", replacements=[None, None, "账期以最终合同为准。"],
                kind="condition", label="回款", source_names=[], add_references=["P9.1"], remove_references=[])


def test_exact_patch_keeps_unrelated_clauses_and_frozen_exhibit_without_rewriting():
    req = editing()
    original = deepcopy(req["previous"])
    schema = point_schema(req)
    assert schema.__name__ == "OutlineCopyEdit"
    assert schema.wire_schema()["properties"]["replacements"]["minItems"] == 3
    assert req["editable_clauses"] == ["验收之后方可收款。", "定金为2.8万元；", "还需核对账期。"]
    page = assemble_point(req, schema(**patch()))
    assert page.points[1].text == "验收之后方可收款。定金为2.8万元；账期以最终合同为准。"
    assert page.points[1].references == ["P18.1", "P9.1"]
    assert req["previous"] == original
    assert dict(page.model_dump(), points=original["points"]) == original
    assert page.points[0].model_dump() == original["points"][0]
    req["editable_clauses"][0] = "改变了原句。"
    with pytest.raises(ValueError, match="does not address"):
        assemble_point(req, schema(**patch()))


@pytest.mark.parametrize("override", [dict(field="point_1"), dict(replacements=[None]),
                                     dict(replacements=[None]*4), dict(headline="不可改写的字段"),
                                     dict(add_references=["P9.2"]), dict(add_references=["P22.1"]),
                                     dict(remove_references=["P9.1"])])
def test_patch_cannot_move_add_clauses_guess_citations_or_change_other_fields(override):
    with pytest.raises(ValueError):
        point_schema(editing())(**(patch() | override))


def test_explicit_deletion_cannot_make_an_empty_comment():
    req = editing()
    schema = point_schema(req)
    assert assemble_point(req, schema(**dict(patch(), replacements=[None, "", None]))).points[1].text == (
        "验收之后方可收款。还需核对账期。")
    with pytest.raises(ValueError):
        assemble_point(req, schema(**dict(patch(), replacements=[""]*3)))
    for fields in [["point_3"], ["point_1", "point_2"], ["points"], ["headline"], ["page"]]:
        assert editable_clauses(dict(req, editable_fields=fields)) is None


def test_added_disclosure_keeps_the_original_table_and_all_three_new_passages():
    req = editing()
    old = ["P18.1", "P18.2", "P18.3", "P9.1", "P19.1"]
    new = ["P31.1", "P31.2", "P31.3"]
    req["previous"]["points"][1]["references"] = old
    req["original"] = [dict(passages={k: "Verbatim passage" for k in old + new + ["P31.4"]})]
    schema = point_schema(req)
    change = dict(patch(), add_references=new)
    assert assemble_point(req, schema(**change)).points[1].references == old + new
    assert assemble_point(req, schema(**dict(change, remove_references=["P18.2"]))).points[1].references == (
        [old[0]] + old[2:] + new)
    for invalid in [dict(add_references=new+["P31.4"]), dict(add_references=["P18.2"]),
                    dict(add_references=new+new), dict(remove_references=old+old),
                    dict(remove_references=old, add_references=[])]:
        with pytest.raises(ValueError):
            assemble_point(req, schema(**(change | invalid)))
    assert req["previous"]["points"][1]["references"] == old


def test_strict_editor_must_fix_unproved_amount_before_any_review_of_the_patch():
    class Editor(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert req["editable_clauses"] == ["未能核实可比期间的完整财务表现。"]
                assert "editable_clauses" in messages[0]["content"]
                self.edits += 1
                text = "客户须预付999999元。" if self.edits == 1 else "还需核对客户解约权。"
                return schema(field="point_2", label="跟踪条件", kind="limitation",
                              source_names=[], add_references=[f"P{self.check}.1"],
                              remove_references=[f"P{self.primary}.1"], replacements=[text])
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__.endswith("Review"):
                for vote in fixture.verdicts:
                    vote.finding = "verified" if vote.accepted else "evidence_error"
            result = schema.model_validate(fixture.model_dump())
            if schema.__name__ == "OutlineSourceReview":
                for vote in result.verdicts:
                    if not vote.accepted:
                        vote.edit_fields = ["point_2"]
            return result

    gateway = Editor(reject=True)
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert gateway.edits == 2
    report = result.guided_report
    assert report.pages[0].points[1].text == "还需核对客户解约权。"
    assert len(report.history) == 1
    assert sum(v.accepted for r in report.reviews for v in r.verdicts) == 48
    require_approved(result)
    report.routes[1].priorities[0] = "改动了写稿前确定的范围"
    with pytest.raises(ValueError):
        require_approved(result)


@pytest.mark.parametrize("correct,stop,expected", [(True, False, 1), (False, False, 3), (True, True, 0)])
def test_one_invalid_draft_comment_can_only_spend_the_remaining_attempts(correct, stop, expected):
    class Writer(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert req["editable_fields"] == ["point_2"]
                assert req["editable_clauses"] == ["客户须预付999999元。"]
                assert "999999" in req["validation_error"]
                assert req["previous"]["points"][0]["text"] == "生产取决于用水许可。"
                self.edits += 1
                text = "实际回款尚待核实。" if correct else "客户须预付999999元。"
                return schema(field="point_2", label="回款条件", kind="limitation", source_names=[],
                              add_references=[], remove_references=[], replacements=[text])
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                fixture.pages[0].points[1].text = "客户须预付999999元。"
            if schema.__name__.endswith("Review"):
                for vote in fixture.verdicts:
                    vote.finding = "verified"
            return schema.model_validate(fixture.model_dump())

    gateway = Writer()
    gateway.settings = type(gateway.settings)(stop_on_first_error=stop)
    result = analyse(gateway)
    assert gateway.writes.count("company") == 1
    assert gateway.edits == expected, result.failure_details
    if correct and not stop:
        assert is_complete(result), result.failure_details
        points = result.guided_report.pages[0].points
        assert [p.text for p in points] == ["生产取决于用水许可。", "实际回款尚待核实。"]
        assert all(p.references == ["P1.1"] for p in points)
        require_approved(result)
    else:
        assert not is_complete(result)
        assert not any(op.endswith("Review") for _, op in gateway.calls)


def test_unsupported_compound_name_requires_an_actual_change_to_the_visible_text():
    class Writer(Gateway):
        attempts = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert req["unavailable_names"] == ["Paper Mill Production"]
                assert req["editable_fields"] == ["point_1"]
                self.attempts += 1
                remove_only = self.attempts == 1
                if not remove_only:
                    assert "No supplied passage" in messages[-1]["content"]
                return schema(field="point_1", label="经营条件", kind="fact",
                              source_names=[] if remove_only else ["Paper Mill"],
                              replacements=[None if remove_only else "Paper Mill的生产依靠用水许可。"],
                              add_references=[], remove_references=[])
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                point = fixture.pages[0].points[0]
                point.text = "Paper Mill Production依靠用水许可。"
                point.source_names = ["Paper Mill Production"]
            if schema.__name__.endswith("Review"):
                for vote in fixture.verdicts:
                    vote.finding = "verified"
                    if vote.key == "company" and schema.__name__ == "OutlineSourceReview":
                        vote.checked_names = ["Paper Mill"]
            return schema.model_validate(fixture.model_dump())

    gateway = Writer()
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert gateway.attempts == 2
    assert gateway.writes.count("company") == 1
    assert result.guided_report.pages[0].points[0].text == "Paper Mill的生产依靠用水许可。"
    require_approved(result)
