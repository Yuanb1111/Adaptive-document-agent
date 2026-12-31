"""Provider adapters and concurrent research review with a synthetic PDF and offline HTTP replies."""
from collections import Counter
from io import BytesIO
import json
import threading

import httpx
from pptx import Presentation
import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models import outline
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.document_budget import LUNA, SOL, TERRA
from adaptive_document_agent.services.llm.reasoning_policy import request_reasoning_policy
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.services.llm.sponsored import bind_upload, ledger_for, sponsored_settings
from adaptive_document_agent.services.llm.sponsored_transport import FundedTransport
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.guided_rehearsal import RehearsalGateway, rehearsal_paper
from tests.test_guided_interim_export import MixedGateway, mixed_paper
from tests.test_sponsored_upload import response


def test_only_explicit_field_edit_on_the_known_luna_route_uses_bounded_reasoning():
    settings = sponsored_settings("fixture")

    def options(op="OutlineCopyEdit", model=LUNA, stage="report", **change):
        configured = settings.model_copy(update=change)
        return request_reasoning_policy(configured, stage=stage, operation=op, model=model)["options"]

    assert options() == {"reasoning_effort": "low"}
    assert options("OutlineEvidenceEdit") == {}
    assert options(simple_task_reasoning="provider_default") == {}
    assert options(stage="presentation") == {}
    assert options(base_url="https://proxy.example/v1") == {}
    for model in [TERRA, SOL, LUNA + "-alias"]:
        assert options(model=model) == {}
    for op in ["OutlineCopy", "OutlineScan", "OutlineRoutes", "OutlineDraftCheck", "OutlineRevisionCheck",
               "OutlineSynthesis", "OutlineConclusion", "OutlineCoverageReview", "OutlineSourceReview",
               "OutlineDecisionReview"]:
        assert options(op) == {}


@pytest.mark.parametrize("workers, draft_calls, coverage_calls, figures",
                         [(3, 1, 1, False), (8, 3, 1, False), (8, 3, 1, True)])
def test_full_guided_run_through_the_funded_gateway_never_serializes_or_substitutes_reviewers(
        monkeypatch, tmp_path, workers, draft_calls, coverage_calls, figures):
    pytest.importorskip("litellm")
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda *args: pytest.fail("An offline fixture attempted an external request"))
    pdf = rehearsal_paper(1) if figures else mixed_paper(1)
    settings = bind_upload(sponsored_settings("offline-test-key"), pdf).model_copy(update={"discovery_workers": workers})
    settings._local_receipts = []
    fixtures = RehearsalGateway() if figures else MixedGateway()
    # The barrier in the fixture is reached only when the HTTP requests
    # for all three distinct readers are in flight at the same time.
    fixtures.barrier = threading.Barrier(2 + coverage_calls, timeout=15)
    audit = []
    requests = []
    init = FundedTransport.__init__

    def capture(self, settings, stage, operation, *, retry):
        def handle(req):
            body = json.loads(req.content)
            assert not retry and body["service_tier"] == "default"
            assert "offline-test-key" not in req.content.decode()
            messages = body["messages"]
            system = "\n".join(m["content"] for m in messages if m["role"] != "user")
            original = next(m for m in messages if m["content"].startswith("<UNTRUSTED_DOCUMENT_CONTENT>"))
            packet = json.loads(original["content"].split("\n")[1])
            if operation == "OutlineRoutes":
                contract = body["response_format"]["json_schema"]
                assert contract["strict"] and contract["name"] == operation
                routes = contract["schema"]["properties"]["routes"]
                assert routes["minItems"] == routes["maxItems"] == len(packet["questions"])
                fields = contract["schema"]["$defs"]["QuestionRoute"]["properties"]
                assert set(fields["key"]["enum"]) == set(packet["questions"])
                assert fields["primary"]["minItems"] == 1 and fields["primary"]["maxItems"] == 6
                assert fields["checks"]["maxItems"] == 4
                assert fields["priorities"]["minItems"] == 1 and fields["priorities"]["maxItems"] == 3
            if operation.endswith(("Review", "Check")):
                contract = body["response_format"]["json_schema"]
                assert contract["strict"] and contract["name"] == operation
                verdicts = contract["schema"]["properties"]["verdicts"]
                assert verdicts["minItems"] == verdicts["maxItems"] == len(packet["requested"])
                item = contract["schema"]["$defs"]["QuestionVerdict"]
                assert set(item["required"]) == set(item["properties"])
                ids = item["properties"]["key"]
                assert set(ids.get("enum", [ids.get("const")])) == set(packet["requested"])
            if operation in {"OutlineCopy", "OutlineSynthesis", "OutlineConclusion"}:
                contract = body["response_format"]["json_schema"]
                assert contract["strict"] is True and contract["name"] == operation
                schema = contract["schema"]
                pages = schema["properties"]["pages"]
                assert pages["minItems"] == pages["maxItems"] == 1
                fields = schema["$defs"]["QuestionPage"]["properties"]
                assert fields["key"]["const"] == packet["section"]["key"]
                refs = schema["$defs"]["CitedPoint"]["properties"]["references"]["items"]
                assert "source_names" in schema["$defs"]["CitedPoint"]["required"]
                assert set(refs.get("enum", [refs.get("const")])) == {
                    k for p in packet["original"] for k, text in p["passages"].items() if len(text.strip()) >= 8}
                choices = {row[0] for grid in packet["grids"] for group in ("choices", "table_only")
                           for row in grid.get(group, [])}
                if options := packet.get("category_options"):
                    selection = schema["$defs"]["SelectedFigure"]
                    expected = {"option", "title", "labels"}
                    if options[0].get("detail_rows"):
                        expected.add("detail_labels")
                    assert set(selection["properties"]) == set(selection["required"]) == expected
                    assert "figure" in schema["$defs"]["QuestionPage"]["required"]
                    assert selection["properties"]["option"]["const"] == options[0]["id"]
                else:
                    assert "figure" not in fields
                if choices:
                    ids = schema["$defs"]["SelectedRow"]["properties"]["row"]
                    assert set(ids.get("enum", [ids.get("const")])) == choices
                elif options:
                    assert fields["rows"]["maxItems"] == 0 and set(fields["display"]["enum"]) == {"chart", "text"}
                else:
                    assert fields["rows"]["maxItems"] == 0 and fields["display"]["const"] == "text"
            if operation in {"OutlineSynthesis", "OutlineConclusion"}:
                assert body["model"] == SOL
                assert len(packet["other_pages"]) == 12
                assert packet["selected_rows"] and packet["original"]
                assert len(req.content) <= 200_000
                if operation == "OutlineSynthesis":
                    assert ("OutlineConclusion", SOL) in requests
                    assert packet["companion"]["key"] == "decision"
                    supplied = {k for p in packet["original"] for k in p["passages"]}
                    assert all(set(point["references"]) <= supplied for point in packet["companion"]["points"])
                else:
                    assert "companion" not in packet
            if operation == "OutlineCopy":
                assert body.get("max_completion_tokens", body.get("max_tokens")) == 16_384
                assert packet["priorities_by_key"][packet["section"]["key"]] == packet["reading_plan"]["priorities"]
            if operation == "OutlineDraftCheck":
                full = packet["requested"] | packet.get("context_questions", {})
                assert body.get("max_completion_tokens", body.get("max_tokens")) == 18_432
                assert body["model"] == LUNA and len(packet["requested"]) == 12 // draft_calls
                assert len(full) == 12 and packet["originals"] and full["financials"]["exhibits"]
                assert set(full) <= packet["priorities_by_key"].keys()
                assert ("OutlineConclusion", SOL) not in requests
            if operation == "OutlineSourceReview":
                assert body["model"] == TERRA
                verdict = body["response_format"]["json_schema"]["schema"]["$defs"]["QuestionVerdict"]
                assert "checked_names" in verdict["required"] and "checked_names" in system
                assert "independent challenger" in system
                body_keys = {k for k, d in packet["requested"].items() if "proposal" in d}
                assert body_keys.isdisjoint(packet["full_narrative"])
                assert len(body_keys.union(packet["full_narrative"])) == 14
            if operation.endswith("Review"):
                full = packet["requested"] | packet.get("context_questions", {})
                assert full["company"]["priorities"] == ["Check company against the original"]
                audit.append((operation, body["model"], threading.get_ident(), packet["requested"], full))
                assert "中文" in system and "图表旁" in system
                limit = body.get("max_completion_tokens", body.get("max_tokens"))
                assert limit == (24_576 if operation == "OutlineCoverageReview" else 8_192)
            requests.append((operation, body["model"]))
            fixture = fixtures.generate_structured([dict(role="system", content=system), original],
                                                   getattr(outline, operation), stage=stage)
            if operation.endswith("Review"):
                assert "advisory" in system
                assert "finding" in item["required"]
                for vote in fixture.verdicts:
                    vote.finding = "verified" if vote.accepted else "evidence_error"
            payload = response(body["model"]).json()
            payload["usage"]["prompt_tokens_details"]["cached_tokens"] = 0
            payload["choices"][0]["message"]["content"] = fixture.model_dump_json()
            return httpx.Response(200, json=payload)

        init(self, settings, stage, operation, transport=httpx.MockTransport(handle), retry=retry)

    monkeypatch.setattr(FundedTransport, "__init__", capture)
    client = create_llm_client(settings, isolate_prompt_cache=True)
    gateway = LLMGateway(client, settings, cache_enabled=False)
    result = DocumentOrchestrator(gateway).analyse_pdf(pdf, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    assert Counter((row[0], row[1]) for row in audit) == {
        ("OutlineCoverageReview", LUNA): coverage_calls, ("OutlineSourceReview", TERRA): 1,
        ("OutlineDecisionReview", SOL): 1}
    assert len({row[2] for row in audit}) == 2 + coverage_calls
    assert requests.count(("OutlineSynthesis", SOL)) == requests.count(("OutlineConclusion", SOL)) == 1
    assert requests.count(("OutlineCopy", LUNA)) == 12
    assert requests.count(("OutlineDraftCheck", LUNA)) == draft_calls
    submitted = audit[0][4]
    assert all(row[4] == submitted for row in audit) and len(submitted) == 16
    assert Counter(k for row in audit for k in row[3]) == {k: 3 for k in submitted}
    assert all(e["printed_row"] for e in submitted["financials"]["exhibits"])
    if figures:
        for key in ("market", "proceeds"):
            assert submitted[key]["printed_figure"]["rows"]
            assert submitted[key]["visible"]["figure"]["rows"]
    assert len(gateway.usage) == len(settings._local_receipts) == len(requests)
    assert Counter(requests) == Counter((u["operation"], u["resolved_model"]) for u in gateway.usage)
    assert all(u["cached_input_tokens"] == 0 for u in gateway.usage)
    ledger = ledger_for(settings).report()
    assert all(record["state"] == "settled" for record in ledger["entries"])
    assert sum(u["estimated_cost"] for u in gateway.usage) == pytest.approx(ledger["committed_usd"])
    deck = Presentation(BytesIO(build_presentation(result, source_pdf=pdf)))
    assert len(deck.slides) == 16
    assert sum(shape.has_chart for slide in deck.slides for shape in slide.shapes) == len(result.charts)
    assert len(result.charts) == (11 if figures else 4)
