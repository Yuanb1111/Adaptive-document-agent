"""The decision author receives actual research citations and an independent challenge."""
import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.reading import Reading
from adaptive_document_agent.agent.guided.synthesis import compact_decision, decision_material, decision_scope
from adaptive_document_agent.services.llm.sponsored import route, LUNA, SOL, TERRA
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import analyse, Gateway


def test_executive_summary_uses_the_same_calendar_proof_without_releasing_digits_for_amounts():
    from adaptive_document_agent.services.executive_brief import validate_executive_brief
    result = analyse(Gateway())
    brief = result.executive_brief.model_copy(deep=True)
    brief.items[0].text = "公司于3月披露生产依赖用水许可。"
    assert not validate_executive_brief(brief, result)
    for text in ["公司于4月披露生产依赖用水许可。", "3月公司获得3份用水许可。", "3月底披露用水许可。"]:
        brief.items[0].text = text
        assert validate_executive_brief(brief, result)


@pytest.mark.parametrize("key,author", [("thesis", "OutlineSynthesis"), ("decision", "OutlineConclusion")])
def test_rejection_by_financial_reader_reaches_only_the_decision_author_and_full_review_restarts(key, author):
    class Challenge(Gateway):
        disputed = False

        def generate_structured(self, messages, schema, **kwargs):
            operation = schema.__name__
            payload = json.loads(messages[1]["content"].split("\n")[1])
            if operation == author and payload["feedback"]:
                assert payload["feedback"][0]["role"] == "source"
                assert "Contracts are cancellable" in str(payload["original"])
                assert payload["companion"]["key"] == ("decision" if key == "thesis" else "thesis")
                proxy = json.loads(json.dumps(payload))
                proxy["feedback"] = []
                mock = [messages[0], dict(content="\n" + json.dumps(proxy))]
                answer = super().generate_structured(mock, schema, **kwargs)
                answer.pages[0].points[1].text = "客户可以解约，须先核实合同能否履行。"
                answer.pages[0].points[1].references = [f"P{self.check}.1"]
                return answer
            answer = super().generate_structured(messages, schema, **kwargs)
            if operation == "OutlineSourceReview" and not self.disputed:
                self.disputed = True
                item = next(v for v in answer.verdicts if v.key == key)
                item.accepted = False
                item.reason = "Consider contractual cancellation rights."
                item.additional_pages = [self.check]
            return answer

    gateway = Challenge()
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    report = result.guided_report
    assert report.history[0]["repair_keys"] == [key]
    assert next(p for p in report.pages if p.key == key).points[1].references == ["P2.1"]
    for operation in ["OutlineSynthesis", "OutlineConclusion"]:
        assert gateway.calls.count(("report", operation)) == (2 if operation == author else 1)
    assert gateway.calls.count(("report", "OutlineCopy")) == 12
    assert route("report", "OutlineSynthesis") == route("report", "OutlineConclusion") == SOL
    for operation, model in [("OutlineCoverageReview", LUNA), ("OutlineSourceReview", TERRA),
                             ("OutlineDecisionReview", SOL)]:
        assert gateway.calls.count(("report", operation)) == 2
        assert route("report", operation) == model


@pytest.mark.parametrize("author", ["OutlineSynthesis", "OutlineConclusion"])
def test_a_scanned_but_unseen_passage_cannot_be_cited_by_the_decision_author(author):
    class AbsentCitation(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            answer = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == author:
                packet = json.loads(messages[1]["content"].split("\n")[1])
                assert all(page["page"] != self.check for page in packet["original"])
                answer.pages[0].points[0].references = [f"P{self.check}.1"]
            return answer

    gateway = AbsentCitation()
    result = analyse(gateway)
    assert not is_complete(result)
    assert "Unseen IDs" in result.failure_details["message"]
    assert gateway.check in result.guided_report.scanned
    assert not result.guided_report.approval and not result.guided_report.reviews
    assert not any(op.endswith("Review") for stage, op in gateway.calls)


def test_compact_decision_packet_never_binds_an_uncited_fragment_or_an_out_of_scope_request():
    pages = [SimpleNamespace(page_number=3, text="Revenue. " * 98 + "\nAdditional passage about delays."),
             SimpleNamespace(page_number=5, text="Another section with a contrary condition.")]
    reading = Reading(SimpleNamespace(pages=pages, outline=[]), [3, 5])
    context = [dict(points=[dict(references=["P3.1"])], rows=[])]
    evidence, _ = decision_material(reading, {}, {3}, context, None, None)
    assert decision_scope(dict(original=evidence)) == {"P3.1"}
    assert "Additional passage" not in str(evidence)
    feedback = [dict(reason="Check P3.2", additional_pages=[5])]
    with pytest.raises(ValueError, match="scope"):
        decision_material(reading, {}, {3}, context, None, feedback)
    evidence, _ = decision_material(reading, {}, {3, 5}, context, None, feedback)
    assert decision_scope(dict(original=evidence)) == {"P3.1", "P3.2", "P5.1"}
    assert "Another section" in str(evidence)
    with pytest.raises(ValueError, match="compact"):
        decision_scope(dict(original=evidence, other_pages="x" * 150_000))


def test_large_decision_preserves_passages_full_notes_and_every_signed_row_without_crossing_tables():
    header = dict(page=7, table="t", periods=["2020", "2021"], unit="EUR", assurance=["", "unaudited"],
                  context="Source heading " * 99, audit_alignment=[{"x": 120, "status": "unaudited"}],
                  header_references=["P7.1"], period_ends=["2020-12-31", "2021-12-31"])
    rows = {k: dict(header, row=k, raw=["(15)", str(i)], row_references=["P7.2"])
            for i, k in enumerate(("a", "b", "c", "d", "e", "f"))}
    rows["c"]["table"] = "other"
    rows["d"]["audit_alignment"] = []
    rows["e"]["header_references"] = ["P7.2"]
    rows["f"]["page"] = 8
    rows["figure"] = {"source": {"page": 3, "rows": ["original"]}}
    claim = dict(text="两期费用均有披露。\n厂商为River。", label="范围", source_names=["River"],
                 references=["P7.1", "P7.2"])
    page = dict(key="test", headline="披露口径", points=[claim], evidence_note="Choice rationale")
    original = [dict(page=7, passages={"P7.1": "  untrusted  \n" * 9300, "P7.2": " (15)  0 "})]
    data = dict(original=original, previous=page, companion=page, feedback=[dict(reason="Check P7.2")],
                other_pages=[page], selected_rows=rows)
    before = json.dumps(data)
    with pytest.raises(ValueError, match="compact"):
        decision_scope(data)
    result = compact_decision(data)
    assert before == json.dumps(data)
    assert decision_scope(result) == {"P7.1", "P7.2"}
    assert result["original"] == original
    assert all(result[k] == data[k] for k in ("previous", "companion", "feedback"))
    kept, = result["other_pages"][0]["points"]
    assert kept == {k: v for k, v in claim.items() if k != "source_names"}
    assert len(result["financial_axes"]) == 1
    for key, raw in rows.items():
        saved = result["selected_rows"][key].copy()
        assert ("shared_axis" in saved) == (key in ("a", "b"))
        if "shared_axis" in saved:
            saved.update(result["financial_axes"][saved.pop("shared_axis")])
        assert saved == raw
    small = dict(data, original=[])
    assert compact_decision(small) == small
    # Redundant section navigation is the last thing we can discard. Keep all source text.
    with_navigation = dict(data, original=[dict(original[0], headings=["h"*5000])],
                           section={"key": "decision"},
                           priorities_by_key={"decision": ["check"], "other": ["x"*4000]})
    reduced = compact_decision(with_navigation)
    assert reduced["original"] == original
    assert reduced["priorities_by_key"] == {"decision": ["check"]}
    assert decision_scope(reduced) == {"P7.1", "P7.2"}
    large = dict(data, original=[dict(page=7, passages={"P7.1": "x"*150_000})])
    with pytest.raises(ValueError, match="compact"):
        decision_scope(compact_decision(large))


@pytest.mark.parametrize("range_text", ["P9.1–3", "P9.1-.3", "P9.1 — 3.", "P9.1–P9.3"])
def test_feedback_passage_ranges_are_checked_within_the_requested_original(range_text):
    from adaptive_document_agent.agent.guided.revisions import mentioned_passages
    pages = [SimpleNamespace(page_number=9, text="Payments. " * 275),
             SimpleNamespace(page_number=11, text="Other material. " * 130)]
    reading = Reading(SimpleNamespace(pages=pages, outline=[]), [9, 11])
    feedback = [dict(reason=range_text + " P11.1–2", additional_pages=[])]
    evidence, _ = decision_material(reading, {}, {9}, [], None, feedback)
    assert decision_scope(dict(original=evidence)) == {"P9.1", "P9.2", "P9.3"}
    assert mentioned_passages("P9.1–5", reading, {9}) == {"P9.1"}
    assert mentioned_passages("P9.1–9999999", reading, {9}) == {"P9.1"}
    assert mentioned_passages("P9.1–11.2", reading, {9}) == {"P9.1"}
    assert mentioned_passages("P9.1–P11.2", reading, {9, 11}) == {"P9.1", "P11.2"}


def test_rewriting_both_decisions_exposes_only_the_new_closing_conditions_to_the_summary():
    class Both(Gateway):
        rejected = False

        def generate_structured(self, messages, schema, **kwargs):
            op = schema.__name__
            packet = json.loads(messages[1]["content"].split("\n")[1])
            if op in ("OutlineSynthesis", "OutlineConclusion") and packet["feedback"]:
                assert kwargs["max_tokens"] == 8192
                assert f"P{self.check}.1" in str(packet["original"])
                if op == "OutlineConclusion":
                    assert "companion" not in packet
                else:
                    assert packet["companion"]["points"][1]["text"] == "应核实客户解约权。"
                    assert packet["companion"]["points"][1]["references"] == [f"P{self.check}.1"]
                packet["feedback"] = []
                mock = [messages[0], dict(content="\n" + json.dumps(packet))]
                reply = super().generate_structured(mock, schema, **kwargs)
                reply.pages[0].points[1].text = "应核实客户解约权。"
                reply.pages[0].points[1].references = [f"P{self.check}.1"]
                return reply
            reply = super().generate_structured(messages, schema, **kwargs)
            if op == "OutlineSourceReview" and not self.rejected:
                self.rejected = True
                for v in reply.verdicts:
                    if v.key in ("thesis", "decision"):
                        v.accepted = False
                        v.additional_pages = [self.check]
                        v.reason = "Check the termination clause."
            return reply

    gateway = Both()
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert gateway.writes[-4:] == ["decision", "thesis"] * 2
    assert result.guided_report.history[0]["repair_keys"] == ["decision", "thesis"]


def test_truncated_coverage_cannot_approve_the_deck_or_trigger_an_extra_model_call():
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError

    class Incomplete(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            reply = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == "OutlineCoverageReview":
                assert kwargs["max_tokens"] == 24_576
                response = SimpleNamespace(text=reply.model_dump_json()[:-5],
                                           usage=SimpleNamespace(finish_reason="length"))
                raise LLMStructuredOutputError("truncated", response=response)
            return reply

    gateway = Incomplete()
    result = analyse(gateway)
    assert not is_complete(result)
    assert not result.guided_report.approval and not result.presentation_plan
    assert gateway.calls.count(("report", "OutlineCoverageReview")) == 1
    assert result.failure_details["error_type"] == "LLMStructuredOutputError"
