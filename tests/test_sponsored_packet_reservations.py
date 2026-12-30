"""The full request and the review reserve must fit before transmission."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import httpx
import pytest

from adaptive_document_agent.services.llm.document_budget import (
    BREAK, LIMIT, LUNA, SOL, TERRA, USD, WINDOW, BudgetStop, InsufficientFunds, Usage,
)
from adaptive_document_agent.services.llm.sponsored import ledger_for
from adaptive_document_agent.services.llm.sponsored_transport import FundedTransport, apply_receipt
from adaptive_document_agent.services.llm.text_meter import MAX_PACKET_BYTES, reserve_text
from tests.test_sponsored_upload import ENDPOINT, request, response, settings


def rows(settings):
    with sqlite3.connect(ledger_for(settings).path) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY rowid")]


def compact(model, **changes):
    return request(model=model, service_tier="default", **changes)


@pytest.mark.parametrize("writes", [None, 0, 50])
def test_receipt_distinguishes_reported_writes_from_an_upper_reservation(writes):
    from types import SimpleNamespace
    record = SimpleNamespace(model=LUNA)
    counts = Usage(100, 8, writes=writes)
    apply_receipt(record, counts)
    details = record.cost_details
    assert details["cache_write_tokens"] == writes
    assert ("not reported" in details["basis"]) == (writes is None)
    assert record.estimated_cost == details["estimated_cost_min"] == counts.price(LUNA) / USD
    assert (details["estimated_cost_max"] > record.estimated_cost) == (writes is None)


@pytest.mark.parametrize("cap", [5, 11])
def test_budget_error_uses_the_active_ledger_cap_without_changing_the_default(settings, monkeypatch, cap):
    pytest.importorskip("openai")
    from adaptive_document_agent.services.llm import document_budget
    from adaptive_document_agent.services.llm.exceptions import DocumentBudgetExceeded
    from adaptive_document_agent.services.llm.sponsored_transport import funded_client

    assert LIMIT == 5 * USD
    monkeypatch.setattr(document_budget, "LIMIT", cap * USD)
    with pytest.raises(DocumentBudgetExceeded) as error:
        with funded_client(settings, "report", "OutlineDecisionReview", 1, retry=False) as (_, guard):
            guard.blocked = InsufficientFunds("insufficient funds")
            raise guard.blocked
    assert f"US${cap} limit" in str(error.value)
    assert not rows(settings)


def test_strict_retry_after_a_lost_reply_reports_no_second_send_and_preserves_hold(settings, monkeypatch):
    pytest.importorskip("litellm")
    from pydantic import BaseModel
    from adaptive_document_agent.services.llm import LLMGateway
    from adaptive_document_agent.services.llm.exceptions import DocumentBudgetExceeded
    from adaptive_document_agent.services.llm.routing import create_llm_client

    class Answer(BaseModel):
        value: int

    ledger = ledger_for(settings)
    ledger.import_observed([("prior", i, "report", "text", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 21)])
    sent = []

    def timeout(_transport, req):
        sent.append(req.url)
        raise httpx.ReadTimeout("private upstream diagnostic", request=req)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", timeout)
    gateway = LLMGateway(create_llm_client(settings), settings)
    for _ in range(2):
        with pytest.raises(DocumentBudgetExceeded, match="Strict mode blocked the retry") as error:
            gateway.generate_structured([dict(role="user", content="Return JSON")], Answer,
                                        stage="report", allow_repair=False)
        assert "US$" not in str(error.value) and "private upstream" not in str(error.value)
    assert sent == [httpx.URL(ENDPOINT)]
    holds = [item for item in rows(settings) if item["state"] == "pending"]
    assert len(holds) == 1 and holds[0]["upper"] == holds[0]["reserved"] > 0
    assert ledger.report()["committed_usd"] == pytest.approx(4 + holds[0]["upper"] / USD)


def test_strict_optional_work_is_not_reported_as_a_retry_or_an_exhausted_cap(settings):
    pytest.importorskip("openai")
    from adaptive_document_agent.services.llm.exceptions import DocumentBudgetExceeded
    from adaptive_document_agent.services.llm.request_priority import optional_requests
    from adaptive_document_agent.services.llm.sponsored_transport import funded_client

    ledger = ledger_for(settings)
    ledger.import_observed([("prior", i, "report", "text", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 21)])
    before = rows(settings)
    with optional_requests(), pytest.raises(DocumentBudgetExceeded, match="blocked optional work") as error:
        with funded_client(settings, "report", "text", 1, retry=False) as (_, guard):
            guard.transport = httpx.MockTransport(lambda req: pytest.fail("unexpected send"))
            guard.handle_request(compact(LUNA))
    assert "US$" not in str(error.value) and "retry" not in str(error.value)
    assert rows(settings) == before


@pytest.mark.parametrize("stage,operation,model", [
    ("discovery", "DocumentRoute", LUNA),
    ("semantic", "SemanticResolution", TERRA),
    ("report", "ReportPlan", SOL),
])
def test_keep_review_funds_with_small_packets_and_prior_unsettled_usage(settings, stage, operation, model):
    ledger = ledger_for(settings)
    ledger.import_observed([("earlier", i, "report", "text", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 19)])
    hold = ledger.reserve("lost", 1, "B", "report", "text", LUNA, 240_000, 10_000)
    before = ledger.report()["committed_usd"]
    req = compact(model, messages=[dict(role="system", content="Use the supplied evidence."),
                                   dict(role="user", content='列 "A" – résumé\n'*300)],
                  response_format={"type": "json_schema", "json_schema": {"description": "X"*2000}},
                  max_completion_tokens=16_384)
    encoded = len(json.dumps(json.loads(req.content), ensure_ascii=False).encode("utf8"))
    bound = max(encoded, len(req.content)) + BREAK - MAX_PACKET_BYTES

    def check_sent(r):
        lost, pending = rows(settings)[-2:]
        assert lost["state"] == "pending" and lost["upper"] == hold
        assert pending["state"] == "pending" and pending["input_bound"] == bound
        assert pending["upper"] == Usage(bound, 16_384).price(model, conservative=True)
        assert r.content == req.content
        return response(model)

    guard = FundedTransport(settings, stage, operation, transport=httpx.MockTransport(check_sent))
    guard.handle_request(req)
    assert rows(settings)[-1]["state"] == "settled"
    assert ledger.report()["committed_usd"] == pytest.approx(before + guard.usage.price(model)/USD)


@pytest.mark.parametrize("model", [LUNA, TERRA, SOL])
def test_packet_boundary_and_baseline_never_underfund_long_or_unmeasured_calls(settings, model):
    ledger = ledger_for(settings)
    payload = json.loads(compact(model).content)
    def take(seq, n, arm="B"):
        return reserve_text(ledger, "experiment", seq, arm, "report", "text", payload,
                            packet_bytes=MAX_PACKET_BYTES, wire_bytes=n)
    take(1, MAX_PACKET_BYTES)
    assert rows(settings)[-1]["input_bound"] == BREAK
    take(2, None)
    assert rows(settings)[-1]["input_bound"] == (WINDOW if model == LUNA else BREAK)
    if model == LUNA:
        take(3, MAX_PACKET_BYTES + 1)
        take(4, 256, "A")
        payload["messages"] *= 13
        take(5, 256)
        assert all(row["input_bound"] == WINDOW for row in rows(settings)[1:])
    else:
        with pytest.raises(BudgetStop, match="compact"):
            take(3, MAX_PACKET_BYTES + 1)
        payload["messages"] *= 13
        with pytest.raises(BudgetStop, match="compact"):
            take(4, 256)


def test_small_request_cannot_dip_into_protected_review_funds(settings):
    ledger = ledger_for(settings)
    ledger.import_observed([("earlier", i, "report", "text", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 21)])
    guard = FundedTransport(settings, "semantic", "SemanticResolution",
                            transport=httpx.MockTransport(lambda req: pytest.fail("sent")))
    with pytest.raises(InsufficientFunds):
        guard.handle_request(compact(TERRA))
    assert ledger.report()["committed_usd"] == 4


def test_concurrent_small_requests_cannot_spend_reservations_twice(settings):
    ledger = ledger_for(settings)
    ledger.import_observed([("earlier", i, "report", "text", Usage(1_000_000, 0, writes=0))
                            for i in range(1, 25)])
    def lost(req):
        raise httpx.ReadTimeout("no receipt")
    def attempt(_):
        guard = FundedTransport(settings, "report", "text", transport=httpx.MockTransport(lost))
        try:
            guard.handle_request(compact(LUNA))
        except httpx.ReadTimeout:
            return True
        except InsufficientFunds:
            return False
        pytest.fail("expected lost response or budget stop")
    with ThreadPoolExecutor(max_workers=4) as pool:
        sent = sum(pool.map(attempt, range(32)))
    assert 0 < sent < 32 and not attempt(33)
    assert sum(row["state"] == "pending" for row in rows(settings)) == sent
    assert sum(row["upper"] for row in rows(settings)) <= LIMIT


def test_duplicate_wire_fields_block_before_any_reservation(settings):
    guard = FundedTransport(settings, "report", "text", transport=httpx.MockTransport(
        lambda r: pytest.fail("ambiguous packet sent")))
    raw = b'{"max_completion_tokens":100000,' + compact(LUNA).content[1:]
    with pytest.raises(BudgetStop):
        guard.handle_request(httpx.Request("POST", ENDPOINT, content=raw))
    assert not rows(settings)


def test_oversized_receipt_still_freezes_further_spending(settings):
    def unexpected(req):
        body = response(LUNA).json()
        body["usage"].update(prompt_tokens=BREAK, total_tokens=BREAK+30)
        return httpx.Response(200, json=body)
    guard = FundedTransport(settings, "report", "text", transport=httpx.MockTransport(unexpected))
    with pytest.raises(BudgetStop, match="exceeded"):
        guard.handle_request(compact(LUNA))
    assert rows(settings)[0]["state"] == "disputed"
    with pytest.raises(InsufficientFunds):
        ledger_for(settings).reserve("next", 1, "B", "report", "text", LUNA, 1, 1)
