"""Experimental billing guard around the transport already used by LLMGateway.

It does not originate requests, hold credentials, or change message contents.
"""
from __future__ import annotations

import json
from pathlib import Path
from adaptive_document_agent.services.llm.text_meter import reserve_text, reconcile_response
from .budget import BudgetStop, Ledger, LUNA, Usage

__all__ = ["account", "write_report", "import_baseline", "reserve_text", "reconcile_response"]


def account(directory, document):
    return Ledger(Path(directory) / "budget.sqlite", document)


def write_report(ledger, path):
    result = ledger.report()
    Path(path).write_text(json.dumps(result, indent=2), encoding="utf8")
    return result


def import_baseline(directory, runs):
    """Reconcile audited, pre-ledger cold runs with their per-request counters."""
    def load(path):
        return json.loads(path.read_bytes())

    ledger = None
    for folder in runs:
        proof = load(folder / "verification.json")
        summary = proof["live"]
        policy = summary["policy"]
        document = policy["document_sha256"]
        if ledger is None:
            ledger = account(directory, document)
        if document != ledger.document or summary["retries"] or policy["model"] != LUNA:
            raise BudgetStop("Baseline does not match this comparison")
        usage = load(folder / "live" / "llm_usage.json")
        sent = [json.loads(x) for x in (folder / "live" / "transmissions.jsonl").read_text("utf8").splitlines()]
        if len(usage) != summary["requests"] or len(sent) != len(usage):
            raise BudgetStop("Incomplete historical transmission log")
        items = []
        for i, (item, wire) in enumerate(zip(usage, sent, strict=True), 1):
            if (item["resolved_model"] != LUNA or wire["request"] != i or wire["model"] != LUNA
                    or item["service_tier"] != "default" or wire["endpoint"] != "/v1/chat/completions"
                    or item["total_tokens"] != item["input_tokens"] + item["output_tokens"]):
                raise BudgetStop("Unverified historical usage")
            items.append((folder.name, i, item["stage"], item["operation"],
                          Usage(item["input_tokens"], item["output_tokens"], item["cached_input_tokens"])))
        ledger.import_observed(items)
    if ledger is None:
        raise BudgetStop("Missing prior receipts")
    return write_report(ledger, Path(directory) / "budget.json")
