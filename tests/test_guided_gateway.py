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
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.services.llm.sponsored import bind_upload, ledger_for, sponsored_settings
from adaptive_document_agent.services.llm.sponsored_transport import FundedTransport
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_interim_export import MixedGateway, mixed_paper
from tests.test_sponsored_upload import response


def test_full_guided_run_through_the_funded_gateway_never_serializes_or_substitutes_reviewers(
        monkeypatch, tmp_path):
    pytest.importorskip("litellm")
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda *args: pytest.fail("An offline fixture attempted an external request"))
    pdf = mixed_paper(1)
    settings = bind_upload(sponsored_settings("offline-test-key"), pdf).model_copy(update={"discovery_workers": 3})
    settings._local_receipts = []
    fixtures = MixedGateway()
    # The barrier in the fixture is reached only when the HTTP requests
    # for all three distinct readers are in flight at the same time.
    audit = {}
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
            if operation == "OutlineDraftCheck":
                assert body["model"] == LUNA and len(packet["requested"]) == 12
                assert packet["originals"] and packet["requested"]["financials"]["exhibits"]
                assert ("OutlineConclusion", SOL) not in requests
            if operation == "OutlineSourceReview":
                assert body["model"] == TERRA
                assert "independent challenger" in system
                body_keys = {k for k, d in packet["requested"].items() if "proposal" in d}
                assert body_keys.isdisjoint(packet["full_narrative"])
                assert len(body_keys.union(packet["full_narrative"])) == 14
            if operation.endswith("Review"):
                assert operation not in audit
                audit[operation] = (body["model"], threading.get_ident(), packet["requested"])
                assert "中文" in system and "图表旁" in system
                limit = body.get("max_completion_tokens", body.get("max_tokens"))
                assert limit == (24_576 if operation == "OutlineCoverageReview" else 8_192)
            requests.append((operation, body["model"]))
            fixture = fixtures.generate_structured([dict(role="system", content=system), original],
                                                   getattr(outline, operation), stage=stage)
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
    assert {k: row[0] for k, row in audit.items()} == {
        "OutlineCoverageReview": LUNA, "OutlineSourceReview": TERRA, "OutlineDecisionReview": SOL}
    assert len({row[1] for row in audit.values()}) == 3
    assert requests.count(("OutlineSynthesis", SOL)) == requests.count(("OutlineConclusion", SOL)) == 1
    assert requests.count(("OutlineCopy", LUNA)) == 12
    assert requests.count(("OutlineDraftCheck", LUNA)) == 1
    submitted = [row[2] for row in audit.values()]
    assert submitted[0] == submitted[1] == submitted[2] and len(submitted[0]) == 16
    assert all(e["printed_row"] for e in submitted[0]["financials"]["exhibits"])
    assert len(gateway.usage) == len(settings._local_receipts) == len(requests)
    assert Counter(requests) == Counter((u["operation"], u["resolved_model"]) for u in gateway.usage)
    assert all(u["cached_input_tokens"] == 0 for u in gateway.usage)
    ledger = ledger_for(settings).report()
    assert all(record["state"] == "settled" for record in ledger["entries"])
    assert sum(u["estimated_cost"] for u in gateway.usage) == pytest.approx(ledger["committed_usd"])
    deck = Presentation(BytesIO(build_presentation(result, source_pdf=pdf)))
    assert len(deck.slides) == 16
    assert sum(shape.has_chart for slide in deck.slides for shape in slide.shapes) == 4
