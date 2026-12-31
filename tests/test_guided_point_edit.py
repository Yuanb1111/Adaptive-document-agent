"""A local edit must survive the same citation, layout and three-reader gates as a full page."""
from copy import deepcopy
import json

import pytest

from adaptive_document_agent.agent.guided.fit_edit import LayoutError
from adaptive_document_agent.agent.guided.name_edit import assemble_names, name_packet, name_schema
from adaptive_document_agent.agent.guided.point_edit import (
    CommentError, PatchCapacityError, assemble_paragraph, assemble_point, editable_clauses,
    needs_whole_comment, paragraph_schema, patch_feedback, point_schema,
)
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_draft_schema import draft, packet
from tests.test_guided_report import Gateway, analyse


def test_exact_citation_limit_reserves_one_bounded_rewrite():
    point = dict(text="客户可解除合同。", references=[f"P3.{n}" for n in range(1, 9)])
    assert needs_whole_comment(point)
    point["references"].pop()
    assert not needs_whole_comment(point)


def test_oversize_native_revision_keeps_the_ending_for_repair_and_never_reaches_the_page():
    from adaptive_document_agent.agent.guided.draft_schema import draft_schema
    from adaptive_document_agent.agent.guided.point_edit import bounded_proposal
    from tests.test_guided_draft_schema import native

    previous = draft()
    packet_ = dict(packet("contracts"), previous=previous, feedback=[{"reason": "解释收款条件。"}])
    contract = draft_schema(native(), outline.OutlineCopyEdit, packet_)
    revised = deepcopy(previous)
    revised["points"][0]["text"] = "合同约定在签收之后付款。"
    too_long = "交付条件应按客户逐笔核实。" * 24 + "实际还需核对尾款的结算期限。"
    assert len(too_long) > outline.POINT_TEXT_LIMIT
    revised["points"][1]["text"] = too_long
    proposal = contract(pages=[revised]).pages[0]
    with pytest.raises(PatchCapacityError) as err:
        bounded_proposal(proposal, previous)
    assert err.value.rejected["text"] == too_long
    assert err.value.field == "point_2"
    assert err.value.previous["points"] == [revised["points"][0], previous["points"][1]]
    assert previous == draft()
    with pytest.raises(ValueError):
        outline.PageDraft.model_validate(proposal.model_dump())
    repair = dict(packet_, previous=err.value.previous, editable_fields=[err.value.field])
    paragraph = paragraph_schema(repair)
    candidate = dict(field=err.value.field, **revised["points"][1])
    with pytest.raises(ValueError, match="320"):
        assemble_paragraph(repair, paragraph(**candidate))
    short = "验收后按合同约定结清尾款。"
    fixed = assemble_paragraph(repair, paragraph(**dict(candidate, text=short)))
    assert bounded_proposal(fixed, previous) == fixed
    assert fixed.points[0].text == revised["points"][0]["text"]
    assert fixed.points[1].text == short and fixed.points[1].references == previous["points"][1]["references"]


def test_full_length_replacement_is_retained_until_the_combined_size_check():
    req = dict(editing(), feedback=[{"reason": "核实支付条款。"}])
    replacement = "付款安排以实际合同为准。" * 29
    assert len(replacement) > outline.POINT_TEXT_LIMIT
    result = point_schema(req)(**dict(patch(), replacements=[replacement, None, None]))
    with pytest.raises(PatchCapacityError) as exc:
        assemble_point(req, result)
    assert exc.value.rejected["text"] == replacement + "".join(req["editable_clauses"][1:])


def test_saturated_approved_layout_gets_one_whole_comment_when_a_reader_reopens_it():
    class Editor(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                self.edits += 1
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert req["whole_comment"] and req["editable_fields"] == ["point_2"]
                assert "editable_clauses" not in req and "replacements" not in schema.model_fields
                assert len(req["previous"]["points"][1]["text"]) == outline.POINT_TEXT_LIMIT
                return schema(field="point_2", label="收款", kind="limitation", source_names=[],
                              references=["P2.1"], text="客户解约权可能影响回款。")
            reply = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "company":
                point = reply.pages[0].points[1]
                point.text = "Paper Mill订单待核实。" * 20
                point.source_names = ["Paper Mill"]
                assert len(point.text) == outline.POINT_TEXT_LIMIT
            if schema.__name__.endswith("Review"):
                for vote in reply.verdicts:
                    vote.finding = "verified" if vote.accepted else "evidence_error"
                    if not vote.accepted:
                        vote.checked_names = ["Paper Mill"]
                        vote.edit_fields = ["point_2"]
            return schema.model_validate(reply.model_dump())

    gateway = Editor(reject=True)
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert gateway.edits == 1
    assert result.guided_report.pages[0].points[1].references == ["P2.1"]
    require_approved(result)


def test_repeated_address_in_author_draft_is_once_per_point_before_all_three_reviews():
    class Repeated(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineRoutes":
                next(r for r in reply.routes if r.key == "company").checks = [self.check]
            if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "company":
                self.raw = reply.pages[0]
                self.raw.points[0].references = ["P2.1", "P1.1", "P2.1", "P1.1"]
            if schema.__name__.endswith("Review"):
                packet = json.loads(messages[1]["content"].split("\n")[1])
                points = packet["requested"]["company"]["proposal"]["points"]
                assert [p["references"] for p in points] == [["P2.1", "P1.1"], ["P1.1"]]
            return reply

    gateway = Repeated()
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert gateway.writes.count("company") == 1
    assert gateway.raw.points[0].references == ["P2.1", "P1.1", "P2.1", "P1.1"]
    require_approved(result)
    page = next(p for p in result.guided_report.pages if p.key == "company")
    page.points[0].references.append("P2.1")
    with pytest.raises(ValueError):
        require_approved(result)


def test_repeated_unknown_citation_cannot_disappear_at_deduplication():
    class Unseen(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineCopy" and reply.pages[0].key == "company":
                reply.pages[0].points[0].references = ["P1.1", "P99.1", "P99.1"]
            return reply

    result = analyse(Unseen())
    assert not is_complete(result) and "P99.1" in result.failure_details["message"]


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
    with pytest.raises(ValueError, match="Reduce the total by 1"):
        assemble_point(req, schema(**dict(change, add_references=new+["P31.4"])))
    for invalid in [dict(add_references=["P18.2"]),
                    dict(add_references=new+new), dict(remove_references=old+old),
                    dict(remove_references=old, add_references=[])]:
        with pytest.raises(ValueError):
            assemble_point(req, schema(**(change | invalid)))
    assert req["previous"]["points"][1]["references"] == old


def test_patch_additions_are_limited_to_new_substantive_passages_even_if_none_remain():
    req = editing()
    schema = point_schema(req)
    with pytest.raises(ValueError):
        schema(**dict(patch(), add_references=["P18.1"]))
    req["previous"]["points"][1]["references"].append("P9.1")
    schema = point_schema(req)
    assert schema.wire_schema()["properties"]["add_references"]["maxItems"] == 0
    with pytest.raises(ValueError):
        schema(**patch())
    assert assemble_point(req, schema(**dict(patch(), add_references=[]))).points[1].references == ["P18.1", "P9.1"]


def test_assembled_comment_limit_does_not_reset_per_clause_or_lose_other_fields():
    req = editing()
    accepted = deepcopy(req["previous"])
    attempted = ["须查验收证明。" * 22, None, "签收后付款。" * 30]
    reply = point_schema(req)(**dict(patch(), replacements=attempted))
    with pytest.raises(PatchCapacityError, match="combined paragraph") as failure:
        assemble_point(req, reply)
    err = failure.value
    assert err.previous == req["previous"] == accepted and err.field == "point_2"
    assert err.rejected["text"] == attempted[0] + req["editable_clauses"][1] + attempted[2]
    assert err.rejected["references"] == ["P18.1", "P9.1"]
    contract = paragraph_schema(req)
    fields = contract.wire_schema()["properties"]
    assert fields["text"]["maxLength"] == outline.POINT_TEXT_LIMIT
    answer = dict(err.rejected, field=err.field, text="定金为2.8万元，余款在交付验收后支付。")
    for change in (dict(text=err.rejected["text"]), dict(text="供货商如未完成?"), dict(references=["P12.3"]),
                   dict(field="point_1"), dict(references=[]), dict(text="不应换\n行交货。")):
        with pytest.raises(ValueError):
            contract(**(answer | change))
    result = assemble_paragraph(req, contract(**answer))
    assert result.points[0].model_dump() == accepted["points"][0]
    assert result.points[1].text == answer["text"]
    assert req["previous"] == accepted and result.rows == outline.PageDraft(**accepted).rows


@pytest.mark.parametrize("valid,expected", [(True, 2), (False, 4)])
def test_oversized_patch_switches_to_one_whole_comment_with_the_original_attempt_budget(valid, expected):
    class Editor(Gateway):
        edits = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                self.edits += 1
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert req["editable_fields"] == ["point_2"]
                if self.edits == 1:
                    assert len(req["editable_clauses"]) == 2
                    return schema(field="point_2", label="跟踪条件", kind="limitation", source_names=[],
                                  add_references=["P2.1"], remove_references=[],
                                  replacements=["验收后付款。" * 36, "尚需核对客户解约权。" * 18])
                assert "editable_clauses" not in req and "replacements" not in schema.model_fields
                assert len(req["rejected_comment"]["text"]) > outline.POINT_TEXT_LIMIT
                assert "验收后付款" not in messages[0]["content"]
                assert req["previous"]["points"][0]["text"] == "生产取决于用水许可。"
                return schema(field="point_2", label="跟踪条件", kind="limitation", source_names=[],
                              references=["P2.1"], text="需核对客户解约权。" if valid else "客户须支付99999元。")
            fixture = super().generate_structured(messages, getattr(outline, schema.__name__), **kwargs)
            if schema.__name__ == "OutlineCopy" and fixture.pages[0].key == "company":
                fixture.pages[0].points[1].text = "合同仍待确认。还需核对后续进展。"
            if schema.__name__.endswith("Review"):
                for vote in fixture.verdicts:
                    vote.finding = "verified" if vote.accepted else "evidence_error"
                    if not vote.accepted:
                        vote.edit_fields = ["point_2"]
            return schema.model_validate(fixture.model_dump())

    gateway = Editor(reject=True)
    output = analyse(gateway)
    assert gateway.edits == expected and is_complete(output) == valid, output.failure_details
    if valid:
        require_approved(output)
        assert output.guided_report.pages[0].points[1].references == ["P2.1"]
    else:
        assert output.failed_stage == "research_review" and not output.presentation_plan


def test_retry_recomputes_capacity_and_citation_slots_for_the_assembled_comment():
    req = editing()
    req["section"]["title"] = "合同"
    req["previous"].update(display="text", rows=[])
    proposal = point_schema(req)(**dict(patch(), replacements=["", None, "交付前付款89元。"]))
    page = assemble_point(req, proposal)
    feedback = patch_feedback(req, proposal, CommentError("amount", page, 2, missing=["89", "2.8"]))
    assert feedback["citation_gap"]["in_clauses"] == [[], ["2.8"], ["89"]]
    assert feedback["citation_gap"]["free_slots"] == 6
    assert feedback["rejected_comment"]["text"] == "定金为2.8万元；交付前付款89元。"
    longer = point_schema(req)(**dict(patch(), replacements=[None, None, "交货日期待核实" * 40 + "。"]))
    full = assemble_point(req, longer)
    fit = patch_feedback(req, longer, LayoutError("overflow", full, None))
    assert set(fit["fit_targets"]) == {"point_2"}
    assert fit["fit_targets"]["point_2"]["lines"] == 6
    assert fit["rejected_comment"]["references"] == ["P18.1", "P9.1"]
    assert "citation_gap" not in fit
    assert patch_feedback(req, proposal, ValueError("invalid envelope")) == {}
    assert req["editable_clauses"] == editing()["editable_clauses"]
    assert req["previous"]["points"][1]["references"] == ["P18.1"]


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
                if self.edits == 2:
                    repair = json.loads(messages[-1]["content"].split("\n")[1])
                    assert "999999" not in str(messages[:-1])
                    assert repair["rejected_comment"]["text"] == "客户须预付999999元。"
                    assert repair["rejected_comment"]["references"] == [f"P{self.check}.1"]
                    assert repair["citation_gap"]["in_clauses"] == [["999999"]]
                    assert repair["citation_gap"]["free_slots"] == outline.POINT_REFERENCE_LIMIT - 1
                    assert req["previous"]["points"][1]["references"] == [f"P{self.primary}.1"]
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


def test_name_patch_requires_each_affected_clause_and_keeps_other_clauses_and_citations():
    previous = draft()
    previous["points"][1].update(label="Blue Freight", source_names=["Blue Freight", "River Co"],
        text="交货以签收为准。River Co的Blue Freight正在试点；账期待确认。Blue Freight未投入使用。")
    page = outline.PageDraft.model_validate(previous)
    original = [dict(passages={"P18.1": "River Co      Blue      pilot\n              Freight",
                               "P18.2": "Unrelated paragraph about a different company."})]
    req = name_packet(page, "point_2", {"Blue Freight"}, original)
    assert set(req["rewrite"]) == {"label", "clause_2", "clause_4"}
    assert req["verified_spellings"] == {"River Co": ["P18.1"]}
    assert set(req["original"]) == {"P18.1"}
    assert name_packet(page, "point_2", {"Other Name"}, original) is None
    assert name_packet(page, "point_2", {"Blue Freight"}, []) is None
    assert name_packet(page, "point_2", {"Blue Freight"}, [dict(passages={"P18.1": "Missing other proof"})]) is None
    contract = name_schema(req)
    answer = dict(label="进展", clause_2="River Co的项目正在试点；", clause_4="正式使用待核实。",
                  source_names=["River Co"])
    assert set(contract.wire_schema()["required"]) == set(answer)
    for invalid in [dict(clause_1="越权"), dict(clause_2=None), dict(clause_4=""), dict(references=["P18.2"])]:
        with pytest.raises(ValueError):
            contract.model_validate({**answer, **invalid})
    fixed = assemble_names(page, req, contract.model_validate(answer))
    assert fixed.points[1].text == "交货以签收为准。River Co的项目正在试点；账期待确认。正式使用待核实。"
    assert fixed.points[1].references == ["P18.1"] and fixed.points[1].kind == page.points[1].kind
    assert fixed.points[0] == page.points[0] and fixed.rows == page.rows
    assert page.model_dump() == previous


@pytest.mark.parametrize("persist", [False, True])
def test_unsupported_compound_name_requires_an_actual_change_to_the_visible_text(persist):
    class Writer(Gateway):
        attempts = 0

        def supports_strict_schema(self, stage):
            return True

        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == "OutlineCopyEdit":
                req = json.loads(messages[1]["content"].split("\n")[1])
                assert req["unavailable_names"] == ["Paper Mill Production"]
                assert req["editable_fields"] == ["point_1"]
                assert req["rewrite"] == {"clause_1": "Paper Mill Production依靠用水许可。"}
                assert set(req["original"]) == {f"P{self.primary}.1"}
                self.attempts += 1
                remove_only = self.attempts == 1 or persist
                if self.attempts > 1:
                    assert "No supplied passage" in messages[-1]["content"]
                return schema(source_names=[] if remove_only else ["Paper Mill"],
                              clause_1=req["rewrite"]["clause_1"] if remove_only else "Paper Mill的生产依靠用水许可。")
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
    if persist:
        assert not is_complete(result) and gateway.attempts == 3
        assert not any(op.endswith("Review") for _, op in gateway.calls)
        return
    assert is_complete(result), result.failure_details
    assert gateway.attempts == 2
    assert gateway.writes.count("company") == 1
    assert result.guided_report.pages[0].points[0].text == "Paper Mill的生产依靠用水许可。"
    require_approved(result)
