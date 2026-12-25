"""Isolated, serial research run. All generation stays inside LLMGateway."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import httpx

from adaptive_document_agent.agent.prompting import untrusted_document_message
from adaptive_document_agent.services.llm import LLMGateway, PrivacyMode
from adaptive_document_agent.services.llm.credentials import provider_endpoint
from adaptive_document_agent.services.llm.output_budget import CompletionBudget
from adaptive_document_agent.services.llm.routing import create_llm_client
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from scripts.run_live_checkpoint import settings_for

from .budget import BudgetStop, LUNA, TERRA, SOL
from .meter import account, reconcile_response, reserve_text, write_report

ENDPOINT = "https://api.openai.com/v1"
# Funds needed after each call. Every actual payload is also admitted separately.
# Reserves allow the next large request plus the remaining required evidence checks.
FLOORS = {
    "triage": 1_150_000_000, "crosscheck": 800_000_000,
    "thesis": 320_000_000, "editor": 320_000_000, "review": 30_000_000, "comparison": 0,
}
ROUTES = {"triage": LUNA, "crosscheck": TERRA, "thesis": SOL, "editor": LUNA,
          "review": LUNA, "comparison": LUNA}


def save(path, obj):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), "utf8")
    tmp.replace(path)


def load(path):
    return json.loads(Path(path).read_bytes())


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def check_settings(cfg, model, *, require_strict=True):
    if (model not in ROUTES.values() or cfg.privacy_mode == PrivacyMode.LOCAL_ONLY
            or cfg.provider.value != "openai" or cfg.openai_fast_mode
            or provider_endpoint(cfg.provider, cfg.base_url) != ENDPOINT
            or cfg.model_for("presentation") != model or cfg.model != model
            or (require_strict and not cfg.stop_on_first_error) or cfg.discovery_workers != 1):
        raise BudgetStop("This comparison needs authorized Standard, serial, direct model access")


class Experiment:
    """One identity per physical attempt. An interrupted attempt never refunds itself."""

    def __init__(self, directory, output, document, env):
        self.directory, self.output = Path(directory), Path(output)
        if not (self.directory / "budget.sqlite").is_file():
            raise BudgetStop("Shared comparison account missing")
        if self.output.resolve().parent != self.directory.resolve():
            raise ValueError("Keep checkpoints and the comparison account together")
        self.ledger = account(self.directory, document)
        self.run = self.output.name
        self.configs = {}
        for model in set(ROUTES.values()):
            cfg = settings_for(Path(env), "openai", model).model_copy(update=dict(
                stop_on_first_error=True, openai_fast_mode=False, discovery_workers=1, timeout_seconds=300))
            check_settings(cfg, model)
            self.configs[model] = cfg
        self.output.mkdir(exist_ok=False)
        self.records = []
        self.usage = []

    @contextmanager
    def _call(self, stage, operation, *, essential):
        model = ROUTES[stage]
        cfg = self.configs[model]
        check_settings(cfg, model)
        seq = len(self.records) + 1
        record = dict(request=seq, stage=stage, model=model, operation=operation,
                      state="admission", protected_usd=FLOORS[stage]/1e9)
        self.records.append(record)
        original = httpx.Client._send_single_request

        def persist():
            save(self.output / "calls.json", self.records)
            write_report(self.ledger, self.directory / "budget.json")

        def admitted_send(client, request):
            if (request.method != "POST" or str(request.url) != ENDPOINT + "/chat/completions"
                    or record["state"] != "admission"):
                raise BudgetStop("Duplicate, unassigned or unpriced request blocked")
            body = json.loads(request.content)
            if body.get("model") != model:
                raise BudgetStop("Unapproved routing change")
            hold = reserve_text(self.ledger, self.run, seq, "B", stage, operation, body,
                                protected=FLOORS[stage], essential=essential)
            record.update(state="sent", payload_sha256=sha256(request.content).hexdigest(),
                          reserved_usd=hold/1e9, payload_bytes=len(request.content))
            persist()
            response = original(client, request)
            response.read()
            record.update(http_status=response.status_code)
            if response.status_code != 200:
                raise BudgetStop("No verified usage receipt. Reservation retained")
            reply = response.json()
            cost = reconcile_response(self.ledger, self.run, seq, reply)
            record.update(state="received", inputs=cost.inputs, outputs=cost.outputs, cached=cost.reads,
                          response_sha256=sha256(response.content).hexdigest(),
                          estimated_usd=cost.price(model)/1e9,
                          committed_usd=cost.price(model, conservative=True)/1e9)
            persist()
            return response

        print(f"{seq} {stage} / {model} / {operation}", flush=True)
        try:
            with patch.object(httpx.Client, "_send_single_request", admitted_send):
                gateway = LLMGateway(create_llm_client(cfg, isolate_prompt_cache=False), cfg, cache_enabled=False)
                if gateway.replays_responses:
                    raise BudgetStop("A fresh model call is required")
                yield gateway
                if record["state"] != "received" or len(gateway.usage) != 1:
                    raise BudgetStop("The gateway has no unique receipt")
                receipt, = gateway.usage
                if (receipt.get("resolved_model") != model or receipt.get("status") != "success"
                        or receipt.get("service_tier") != "default" or len(receipt.get("attempts", [])) != 1
                        or receipt.get("finish_reason") != "stop" or receipt.get("operation") != operation
                        or receipt.get("input_tokens") != record["inputs"]
                        or receipt.get("output_tokens") != record["outputs"]
                        or (receipt.get("cached_input_tokens") or 0) != record["cached"]
                        or receipt.get("total_tokens") != record["inputs"] + record["outputs"]):
                    raise BudgetStop("Unexpected model, tier or count in the usage receipt")
                self.usage.append(receipt)
                save(self.output / "llm_usage.json", self.usage)
                record.update(state="validated")
        except Exception as exc:
            record["failure"] = type(exc).__name__
            raise
        finally:
            persist()

    def ask(self, stage, schema, instruction, data, cap, *, essential=True):
        """Static rules and schema precede varying, explicitly untrusted material."""
        messages = [{"role": "system", "content": instruction}, untrusted_document_message(compact(data))]
        if not issubclass(schema, StrictStructuredOutput):
            raise BudgetStop("Specialist reviews and comparisons require a native response schema")
        budget = CompletionBudget(total_ceiling=cap, total_floor=min(4096, cap))
        with self._call(stage, schema.__name__, essential=essential) as gateway:
            value = gateway.generate_structured(messages, schema, stage="presentation",
                                                allow_repair=False, budget=budget)
        save(self.output / f"{len(self.records):03}-{schema.__name__}.json", value.model_dump(mode="json"))
        return value

    def review(self, result, checkpoint):
        from adaptive_document_agent.agent.decision_edition import review_proposal
        with self._call("review", "SemanticReview", essential=True) as gateway:
            review_proposal(gateway, result, checkpoint, print, required=True,
                            save_review=lambda value: save(self.output / "review_verdict.json", value))
        save(self.output / "independent_review.json", result.decision_edition["review"])
