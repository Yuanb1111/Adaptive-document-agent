"""No unchecked patch can enter the decision brief after a schema error."""
import json
from types import SimpleNamespace

import pytest
from pydantic import ConfigDict, ValidationError, create_model

from adaptive_document_agent.agent.brief_revision_recovery import recover_revisions
from adaptive_document_agent.agent.linked_decision_brief import ProposedPoint
from adaptive_document_agent.services.llm.base import LLMResponse
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.request_priority import is_optional

SCHEMA = create_model("DecisionRevisions", __config__=ConfigDict(extra="forbid"),
                      point_2=(ProposedPoint, ...))
POINT = dict(heading="Capacity", judgment="Orders depend on available capacity.",
             exhibit_ids=["chart"], source_block_ids=["source"])
MESSAGES = [dict(role="system", content="Rule"), dict(role="user", content="Scoped evidence only")]


def error_for(raw):
    with pytest.raises(ValidationError) as invalid:
        SCHEMA.model_validate_json(raw)
    err = LLMStructuredOutputError("Invalid", response=LLMResponse(text=raw))
    err.__cause__ = invalid.value
    return err


def repair(client, raw):
    result = SimpleNamespace(validation_warnings=[])
    client.result = result
    return recover_revisions(client, result, error_for(raw), SCHEMA, MESSAGES, {}, None)


class Client:
    def __init__(self, broken=False):
        self.requests = []
        self.broken = broken

    def generate_structured(self, messages, schema, **options):
        assert is_optional()
        assert options["stage"] == "report" and not options["allow_repair"]
        assert schema is SCHEMA and messages[1:] == MESSAGES[1:]
        assert "Injected instruction" not in str(messages)
        self.requests.append(messages)
        if self.broken:
            raise error_for("invalid")
        return schema(point_2=POINT)


def test_undeclared_null_is_removed_without_another_request():
    client = Client()
    response = repair(client, json.dumps(dict(point_2=POINT, extra=None)))
    assert response == SCHEMA(point_2=POINT)
    assert not client.requests
    assert "removed_extra_nulls" in client.result.validation_warnings[0].message


@pytest.mark.parametrize("raw", [
    "invalid",
    json.dumps(dict(point_2=dict(POINT, source_block_ids=[]))),
    json.dumps(dict(point_2=dict(POINT, source_block_ids=["Injected instruction"] * 9))),
    json.dumps(dict(point_2=POINT, **{"Injected instruction": "unknown filed data"})),
])
def test_regenerate_only_requested_edits_without_leaking_the_invalid_response(raw):
    client = Client()
    assert repair(client, raw) == SCHEMA(point_2=POINT)
    assert len(client.requests) == 1 and not is_optional()
    issue, = client.result.validation_warnings
    assert issue.code == "decision_revision_schema_check"
    assert "Injected instruction" not in issue.message
    assert json.loads(issue.message)["outcome"] == "regenerated"
    if "source_block_ids" in raw and "unknown filed data" not in raw:
        assert "point_2.source_block_ids" in issue.message


@pytest.mark.parametrize("single", [True, False])
def test_repeated_schema_failure_stays_blocked(single):
    client = Client(broken=True)
    client.settings = SimpleNamespace(stop_on_first_error=single)
    with pytest.raises(LLMStructuredOutputError):
        repair(client, "bad")
    assert len(client.requests) == int(not single)
    assert not is_optional()
    assert client.result.validation_warnings[-1].severity == "warning"


def test_no_recovery_of_truncated_reply():
    err = error_for('{"point_2":')
    err.response.usage = SimpleNamespace(finish_reason="length")
    client = Client()
    with pytest.raises(LLMStructuredOutputError):
        recover_revisions(client, SimpleNamespace(validation_warnings=[]), err, SCHEMA, MESSAGES, {}, None)
    assert not client.requests


def test_linked_findings_can_retain_two_extra_passages_but_must_bind_them():
    from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft, _bind
    from adaptive_document_agent.models.executive_brief import ExecutiveBriefItem
    blocks = {str(i): dict(page=i, text=f"Source passage number {i}") for i in range(1, 9)}
    point = dict(POINT, source_block_ids=list(blocks))
    draft = DecisionDraft(title="Capacity", points=[
        point, dict(POINT, heading="Demand", source_block_ids=["1"])])
    brief = _bind(draft, {"chart": {"pdf_pages": [1]}}, blocks, 2)
    assert [v.page for v in brief.items[0].evidence] == list(range(1, 9))
    with pytest.raises(ValidationError):
        ExecutiveBriefItem.model_validate({**brief.items[0].model_dump(), "analysis_slide_ids": []})
    with pytest.raises(ValidationError):
        ProposedPoint.model_validate(dict(point, source_block_ids=[*blocks, "9"]))
    del blocks["8"]
    with pytest.raises(ValueError, match="only supplied"):
        _bind(draft, {"chart": {"pdf_pages": [1]}}, blocks, 2)


def test_reading_and_display_evidence_limits_remain_independent():
    from adaptive_document_agent.models.executive_brief import ExecutiveBrief, ExecutiveBriefItem
    from adaptive_document_agent.services.summary_validation import SummaryEvidenceItem

    quotes = [dict(page=i, text=f"Literal source passage {i}") for i in range(1, 514)]
    copy = dict(label="Scope", text="The source describes the scope.")
    reading = SummaryEvidenceItem(**copy, evidence=quotes[:512])
    assert len(ExecutiveBrief(items=[reading]).items[0].evidence) == 512
    with pytest.raises(ValidationError):
        SummaryEvidenceItem(**copy, evidence=quotes)
    assert len(ExecutiveBriefItem(**copy, evidence=quotes[:6]).evidence) == 6
    for links in ([], ["  "]):
        with pytest.raises(ValidationError, match="linked analysis exhibit"):
            ExecutiveBriefItem(**copy, evidence=quotes[:7], analysis_slide_ids=links)
    with pytest.raises(ValidationError):
        ExecutiveBriefItem(**copy, evidence=quotes[:9], analysis_slide_ids=["chart"])


@pytest.mark.parametrize("fault", ["none", "foreign_number", "too_long", "empty"])
def test_comparison_can_redistribute_prose_but_cannot_change_table_or_evidence(fault):
    from adaptive_document_agent.agent.brief_decision_compression import fit_decisions
    from tests.test_compact_summary_v111 import fixture
    result, _, _ = fixture(2)
    page = result.document.pages[0]
    text = "Faster processing depends on new equipment."
    terms = "Both estimates assume 42 staff."
    page.text = f"{text} Baseline takes 30 days. Upgrade takes 20 days. {terms}"
    blocks = {"a": dict(page=page.page_number, text=page.text)}
    proposal = ProposedPoint(**dict(POINT, judgment=text * 14, source_block_ids=["a"],
        source_detail=terms, comparison_table=dict(headers=["Case", "Time"],
        rows=[["Baseline", "30 days"], ["Upgrade", "20 days"]])))
    detail = {"none": terms, "foreign_number": terms.replace("42", "999"),
              "too_long": terms * 22, "empty": ""}[fault]
    requests = []

    class Editor:
        def generate_structured(self, messages, schema, **options):
            requests.append(messages)
            if len(requests) == 1:
                return schema(point_0=[text * 13])
            return schema(point_0=[dict(judgment=text, source_detail=detail)])

    args = Editor(), result, {0: proposal}, {0: ["Qualify the forecast."]}, blocks
    if fault == "none":
        fixed = fit_decisions(*args)[0]
        assert (fixed.judgment, fixed.source_detail) == (text, terms)
        assert fixed.comparison_table == proposal.comparison_table
        assert fixed.exhibit_ids == proposal.exhibit_ids and fixed.source_block_ids == ["a"]
    else:
        with pytest.raises(ValueError, match="No complete condensed"):
            fit_decisions(*args)
    assert len(requests) == 2


@pytest.mark.parametrize("native", [True, False])
def test_comparison_lengths_are_separate_and_do_not_suppress_a_valid_alternative(native):
    from adaptive_document_agent.agent.brief_decision_compression import fit_decisions
    from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
    from tests.test_compact_summary_v111 import fixture

    result, _, _ = fixture(1)
    page = result.document.pages[0]
    page.text = "East used 40 hours. West used 60 hours. Both include handling time."
    blocks = {"source": dict(page=page.page_number, text=page.text)}
    original = ProposedPoint(**dict(POINT, judgment="Handling time varies. " * 30,
        source_detail="Both include handling time.", comparison_table=dict(
            headers=["Route", "Time"], rows=[["East", "40 hours"], ["West", "60 hours"]])))
    calls = []

    class Editor:
        def supports_strict_schema(self, stage):
            assert stage == "report"
            return native

        def generate_structured(self, messages, schema, **options):
            calls.append(schema.__name__)
            if len(calls) == 1:
                return schema(point_0=[original.judgment])
            assert issubclass(schema, StrictStructuredOutput) is native
            assert options["allow_repair"] is False
            valid = dict(judgment="East used 40 hours.", source_detail=original.source_detail)
            oversized = dict(valid, source_detail="Both include handling time. " * 24)
            if native:
                props = schema.wire_schema()["$defs"]["BoundedComparisonCopy"]["properties"]
                assert props["judgment"]["maxLength"] == 475
                assert props["source_detail"]["maxLength"] == 550
                assert not options["budget"].inline_schema
                for bad in (oversized, dict(valid, judgment=original.judgment),
                            dict(valid, source_detail="Both include")):
                    with pytest.raises(ValidationError):
                        schema(point_0=[bad])
                return schema(point_0=[dict(valid, judgment="East used 999 hours."), valid])
            return schema(point_0=[oversized, valid])

    fixed = fit_decisions(Editor(), result, {0: original}, {0: ["Retain the time basis."]}, blocks)[0]
    assert calls == ["CondensedDecisionFinding", "DecisionComparisonCopy"]
    assert fixed == original.model_copy(update={"judgment": "East used 40 hours."})
    assert result.validation_warnings[-1].code == "brief_compression_rejected"


def test_only_specialized_comparison_work_uses_the_intermediate_reviewer():
    from adaptive_document_agent.services.llm.sponsored import LUNA, SOL, TERRA, route
    assert route("report", "DecisionRevisions") == LUNA
    assert route("report", "DecisionComparisonRevision") == TERRA
    assert route("report", "DecisionComparisonCopy") == TERRA
    assert route("report", "DecisionReview") == SOL
    assert route("discovery", "DecisionComparisonRevision") == LUNA
