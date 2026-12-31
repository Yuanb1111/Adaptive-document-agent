"""The author sees the current packet's choices, never a document-wide answer key."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.guided.calls import by_key
from adaptive_document_agent.agent.guided.draft_schema import draft_schema, verdict_schema
from adaptive_document_agent.agent.guided.reading import (
    MissingNumbers, Reading, check_literals, missing_number_hint,
)
from adaptive_document_agent.models.outline import OutlineConclusion, OutlineCopy, OutlineSourceReview, OutlineSynthesis
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput


def native():
    return SimpleNamespace(supports_strict_schema=lambda stage: stage == "report")


def packet(key):
    return dict(section={"key": key}, original=[
        dict(page=9, passages={"P9.1": "Paper contracts", "P9.2": "   "}),
        dict(page=18, passages={"P18.1": "Payment terms"})],
        grids=[dict(choices=[["R72", "Orders"]], table_only=[["M1", "Returns"]])])


def draft():
    return dict(key="contracts", headline="回款取决于履约情况", points=[
        dict(label="合同", kind="fact", text="合同约定按批交货。", references=["P9.1"], source_names=[]),
        dict(label="回款", kind="condition", text="验收之后方可收款。", references=["P18.1"], source_names=[])],
        rows=[dict(row="R72", label="订单"), dict(row="M1", label="退货")],
        display="table", evidence_note="列示分期数据。")


def test_native_copy_requires_exactly_one_page_and_its_own_choices():
    schema = draft_schema(native(), OutlineCopy, packet("contracts"))
    assert issubclass(schema, StrictStructuredOutput) and schema.__name__ == "OutlineCopy"
    assert schema.wire_schema()["properties"]["pages"]["maxItems"] == 1
    assert schema.wire_schema()["$defs"]["CitedPoint"]["properties"]["references"]["maxItems"] == 8
    brief = packet("summary")
    brief["section"]["kind"] = "synthesis"
    plan = draft_schema(native(), OutlineSynthesis, brief).wire_schema()
    assert plan["$defs"]["CitedPoint"]["properties"]["references"]["maxItems"] == 6
    answer = schema.model_validate(dict(pages=[draft()]))
    assert OutlineCopy.model_validate(answer.model_dump()).pages[0].model_dump() == draft()
    omitted = draft()
    del omitted["points"][0]["source_names"]
    with pytest.raises(ValueError):
        schema.model_validate(dict(pages=[omitted]))
    for payload in [draft(), dict(pages=[draft(), draft()]), dict(pages=[dict(draft(), key="other")])]:
        with pytest.raises(ValueError):
            schema.model_validate(payload)
    for ref in ("P9.2", "P18.2", "P17.1"):
        bad = draft()
        bad["points"][0]["references"] = [ref]
        with pytest.raises(ValueError):
            schema.model_validate(dict(pages=[bad]))
    bad = draft()
    bad["rows"][0]["row"] = "R73"
    with pytest.raises(ValueError):
        schema.model_validate(dict(pages=[bad]))


@pytest.mark.parametrize("kind,operation", [("conclusion", OutlineConclusion), ("synthesis", OutlineSynthesis)])
def test_decision_points_have_no_note_channel_on_the_wire(kind, operation):
    data = packet("contracts")
    data["section"]["kind"] = kind
    schema = draft_schema(native(), operation, data)
    assert "pattern" in schema.wire_schema()["$defs"]["CitedPoint"]["properties"]["text"]
    page = draft()
    schema.model_validate(dict(pages=[page]))
    for separator in ("\n", r"\n", "\r"):
        page["points"][0]["text"] = "合同约定按批交货。" + separator + "验收后方可收款。"
        with pytest.raises(ValueError, match="pattern"):
            schema.model_validate(dict(pages=[page]))


def test_native_selection_is_per_call_and_does_not_change_the_text_route():
    data = packet("contracts")
    data["grids"] = []
    schema = draft_schema(native(), OutlineSynthesis, data)
    assert schema.__name__ == "OutlineSynthesis"
    assert schema.wire_schema()["$defs"]["QuestionPage"]["properties"]["rows"]["maxItems"] == 0
    with pytest.raises(ValueError):
        schema.model_validate(dict(pages=[draft()]))
    assert draft_schema(object(), OutlineCopy, data) is OutlineCopy
    data["original"] = [dict(page=4, passages={f"P4.{i}": "Long passage" for i in range(1, 1004)})]
    large = draft_schema(native(), OutlineCopy, data)
    assert large.wire_schema()["properties"]["pages"]["maxItems"] == 1
    assert "P9.1" not in str(large.wire_schema())
    assert "P9.1" not in str(OutlineCopy.model_json_schema())
    with pytest.raises(ValueError, match="substantive"):
        draft_schema(native(), OutlineCopy, dict(data, original=[]))


def test_amount_feedback_uses_only_seen_passages_and_cannot_permit_a_rescaled_value():
    pages = [SimpleNamespace(page_number=3, text="Costs were EUR 735,000."),
             SimpleNamespace(page_number=8, text="Other segment 735 or EUR 735,000,000."),
             SimpleNamespace(page_number=9, text="Orders in a different scope: 735.")]
    reading = Reading(SimpleNamespace(outline=[], pages=pages), [3, 8, 9])
    message = missing_number_hint(reading, {3, 8}, {"735"}, references={"P3.1", "P9.1"})
    assert "735000" in message and "P3.1" in message and "NOT matches" in message
    assert "P8.1" not in message and "P9.1" not in message
    assert "735000" not in missing_number_hint(reading, {3}, {"735%"})
    assert "735000" not in missing_number_hint(reading, {3, 8}, {"735"})
    with pytest.raises(MissingNumbers):
        check_literals("成本735千欧元", reading.resolve(["P3.1"]))
    check_literals("成本735,000欧元", reading.resolve(["P3.1"]))


def test_native_verdict_count_tracks_actual_batch_and_still_rejects_duplicate_keys():
    keys = ["orders", "costs"]
    schema = verdict_schema(native(), OutlineSourceReview, keys)
    assert schema.__name__ == OutlineSourceReview.__name__
    assert schema.wire_schema()["properties"]["verdicts"]["minItems"] == 2
    votes = [dict(key=k, finding="verified", accepted=True, reason="Source checked.", additional_pages=[], edit_fields=[], checked_names=[])
             for k in keys]
    for bad in (votes[:1], votes + votes[:1], [votes[0], dict(votes[1], key="unseen")]):
        with pytest.raises(ValueError):
            schema.model_validate(dict(verdicts=bad))
    reply = schema.model_validate(dict(verdicts=[votes[0]] * 2))
    with pytest.raises(ValueError, match="exactly once"):
        by_key(reply.verdicts, keys)
    assert verdict_schema(object(), OutlineSourceReview, keys) is OutlineSourceReview


@pytest.mark.parametrize("finding", ["verified", "advisory", "evidence_error", "unanswered_requirement",
                                     "misleading_omission", "inconsistent_decision", "unreadable"])
def test_native_reader_must_decide_and_cannot_mark_a_blocking_error_accepted(finding):
    contract = verdict_schema(native(), OutlineSourceReview, ["orders"])
    fields = contract.wire_schema()["$defs"]["QuestionVerdict"]["properties"]
    assert list(fields).index("finding") < list(fields).index("accepted")
    accepted = finding in {"verified", "advisory"}
    item = dict(key="orders", accepted=accepted, finding=finding, reason="Checked claim.",
                additional_pages=[], edit_fields=[], checked_names=[])
    assert contract(verdicts=[item]).verdicts[0].accepted is accepted
    for value in [dict(item, accepted=not accepted), dict(item, finding=None),
                  {k: v for k, v in item.items() if k != "finding"}]:
        with pytest.raises(ValueError):
            contract(verdicts=[value])
    if accepted:
        for change in [dict(edit_fields=["point_2"]), dict(additional_pages=[4])]:
            with pytest.raises(ValueError):
                contract(verdicts=[item | change])
