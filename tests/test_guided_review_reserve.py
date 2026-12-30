"""Real gateway and local HTTP transport, including a tight balance and independent verdicts."""
from collections import Counter
import json
from threading import Barrier, get_ident
from types import SimpleNamespace

import httpx
import pytest

from adaptive_document_agent.agent.guided import review
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.document_budget import LUNA, SOL, TERRA, Usage
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.services.llm.sponsored import bind_upload, ledger_for, sponsored_settings
from adaptive_document_agent.services.llm.sponsored_transport import FundedTransport
from tests.test_sponsored_upload import response


def test_review_reserve_starts_all_readers_then_settles_before_larger_batches(tmp_path, monkeypatch):
    pytest.importorskip("litellm")
    monkeypatch.setenv("IPO_INSIGHT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda *args: pytest.fail("An offline fixture attempted an external request"))
    settings = bind_upload(sponsored_settings("fixture-only"), b"research-reserve").model_copy(
        update={"discovery_workers": 3})
    gateway = LLMGateway(create_llm_client(settings, isolate_prompt_cache=True), settings, cache_enabled=False)
    ledger = ledger_for(settings)
    assert not gateway.using_review_reserve
    ledger.import_observed([("fixture", i, "report", "sample", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 23)])
    assert ledger.report()["available_usd"] == pytest.approx(.6)
    assert gateway.using_review_reserve
    docs = {k: dict(proposal=dict(key=k, points=[dict(references=[ref], source_names=[])]),
                    visible=dict(points=[dict(label="范围", text="原文核对。")]))
            for k, ref in (("long", "P1.1"), ("short", "P2.1"))}
    result = SimpleNamespace(guided_report=SimpleNamespace(scanned=[1, 2]))

    def groups(role, result, documents, reading):
        if role == "coverage":
            yield dict(requested=docs), {1, 2}
            return
        yield dict(requested={"long": docs["long"]},
                   originals=[dict(page=1, passages={"P1.1": "x" * 105_000})]), {1}
        yield dict(requested={"short": docs["short"]},
                   originals=[dict(page=2, passages={"P2.1": "y"})]), {2}

    seen, live = [], []
    barrier = Barrier(3, timeout=25)
    init = FundedTransport.__init__

    def capture(self, settings, stage, operation, *, retry):
        def handle(req):
            body = json.loads(req.content)
            data = next(m for m in body["messages"] if m["content"].startswith("<UNTRUSTED_DOCUMENT_CONTENT>"))
            packet = json.loads(data["content"].split("\n")[1])
            model = body["model"]
            requested = list(packet["requested"])
            seen.append((model, requested, get_ident()))
            if requested != ["long"]:
                barrier.wait()
            else:
                assert packet["originals"] == [dict(page=1, passages={"P1.1": "x" * 105_000})]
                live.append(sum(c["requests"] for c in ledger.report()["entries"] if c["state"] == "pending"))
            payload = response(model).json()
            verdicts = [dict(key=k, accepted=not (model == TERRA and k == "long"),
                             finding="evidence_error" if model == TERRA and k == "long" else "verified",
                             reason="Checked cited table.", additional_pages=[], edit_fields=[], checked_names=[])
                        for k in requested]
            payload["choices"][0]["message"]["content"] = json.dumps(dict(verdicts=verdicts))
            return httpx.Response(200, json=payload)

        init(self, settings, stage, operation, transport=httpx.MockTransport(handle), retry=retry)

    monkeypatch.setattr(review, "_review_inputs", groups)
    monkeypatch.setattr(FundedTransport, "__init__", capture)
    reviews = review._review_all(gateway, result, docs, None)
    assert {m for m, _, _ in seen[:3]} == {LUNA, SOL, TERRA}
    assert len({thread for _, _, thread in seen[:3]}) == 3
    assert [(m, keys) for m, keys, _ in seen[3:]] == [(SOL, ["long"]), (TERRA, ["long"])]
    assert live == [1, 1]
    assert {r.digest for r in reviews} == {review.fingerprint(docs)}
    for record in reviews:
        assert record.examined_pages == [1, 2]
        assert [v.key for v in record.verdicts] == ["long", "short"]
    assert [(r.role, v.key) for r in reviews for v in r.verdicts if not v.accepted] == [("source", "long")]
    assert [(r.role, v.key) for r in reviews for v in r.verdicts if v.finding == "evidence_error"] == [
        ("source", "long")]
    status = ledger.report()
    counts = Counter()
    for entry in status["entries"]:
        counts[entry["state"]] += entry["requests"]
    assert counts == {"historical": 22, "settled": 5}
    assert 4.4 < status["committed_usd"] < 5


def test_missing_or_repeated_question_stops_before_any_review(monkeypatch):
    def duplicate(role, result, documents, reading):
        yield dict(requested={"a": {}}), {1}
        yield dict(requested={"a": {}}), {1}

    monkeypatch.setattr(review, "_review_inputs", duplicate)
    with pytest.raises(ValueError, match="exactly once"):
        review._review_all(SimpleNamespace(), None, {"a": {}, "b": {}}, None)
