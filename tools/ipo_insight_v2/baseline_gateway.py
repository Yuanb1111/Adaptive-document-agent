"""Meter all physical Luna calls, including bounded corrections in the normal agent."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json
from threading import RLock
from unittest.mock import patch

import httpx

from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.routing import create_llm_client

from .budget import BudgetStop, LUNA
from .live import ENDPOINT, check_settings, save
from .meter import reconcile_response, reserve_text, write_report

# Keep the comparison affordable even if a late review rejects the first proposal.
PROTECTED = 1_400_000_000


class LunaGateway(LLMGateway):
    """A live serial gateway with prompt caching and no application response cache."""

    def __init__(self, settings, ledger, folder):
        check_settings(settings, LUNA, require_strict=False)
        super().__init__(create_llm_client(settings, isolate_prompt_cache=False), settings,
                         cache_enabled=False)
        if self.replays_responses:
            raise BudgetStop("The baseline requires live requests")
        self.ledger, self.folder = ledger, folder
        self.run = folder.parent.name
        self.current = ContextVar("baseline_stage", default=None)
        self.serial = RLock()
        self.calls = []
        self.responses = {}
        self.suspended = False

    def record_validation_failure(self, record):
        super().record_validation_failure(record)
        with self.serial, (self.folder / "validation_failures.jsonl").open("a", encoding="utf8") as log:
            print(json.dumps(record, ensure_ascii=False, default=str), file=log)

    @contextmanager
    def assigning(self, stage, op):
        if self.settings.model_for(stage) != LUNA or self.suspended:
            raise BudgetStop("Unexpected stage route or suspended run")
        token = self.current.set((stage, op))
        try:
            yield
        finally:
            self.current.reset(token)
            with self.serial:
                save(self.folder / "llm_usage.json", self.usage)

    def generate_text(self, messages, **kwargs):
        with self.assigning(kwargs["stage"], "text"):
            return super().generate_text(messages, **kwargs)

    def generate_structured(self, messages, response_model, **kwargs):
        name = response_model.__name__
        with self.assigning(kwargs["stage"], name):
            value = super().generate_structured(messages, response_model, **kwargs)
            with self.serial:
                self.responses[name] = value
                artifact = self.folder / f"{len(self.usage):03}-{name}.json"
                save(artifact, value.model_dump(mode="json", by_alias=True))
                if self.calls and self.calls[-1]["operation"] == name:
                    self.calls[-1]["artifact_sha256"] = sha256(artifact.read_bytes()).hexdigest()
                    self.persist()
            return value

    def repair_structured_output(self, error, response_model, **kwargs):
        with self.assigning(kwargs["stage"], "format_repair"):
            return super().repair_structured_output(error, response_model, **kwargs)

    def persist(self):
        save(self.folder / "calls.json", self.calls)
        write_report(self.ledger, self.ledger.path.parent / "budget.json")

    @contextmanager
    def metered(self):
        original = httpx.Client._send_single_request

        def send(client, request):
            with self.serial:
                try:
                    return self._one(original, client, request)
                except BaseException:
                    self.suspended = True
                    raise
                finally:
                    self.persist()

        with patch.object(httpx.Client, "_send_single_request", send):
            yield

    def _one(self, original, client, request):
        context = self.current.get()
        if (self.suspended or context is None or request.method != "POST"
                or str(request.url) != ENDPOINT + "/chat/completions"):
            raise BudgetStop("Unassigned, suspended or unpriced baseline request")
        payload = json.loads(request.content)
        if payload.get("model") != LUNA:
            raise BudgetStop("The baseline can only use Luna")
        stage, op = context
        seq = len(self.calls)+1
        hold = reserve_text(self.ledger,self.run,seq,"A",stage,op,payload,protected=PROTECTED)
        entry = dict(request=seq, stage=stage, operation=op, model=LUNA, state="sent",
                     payload_sha256=sha256(request.content).hexdigest(), reserved_usd=hold/1e9)
        self.calls.append(entry)
        self.persist()
        print(f"{seq} {stage} / {op}", flush=True)
        response = original(client, request)
        response.read()
        entry.update(http_status=response.status_code)
        if response.status_code != 200:
            raise BudgetStop("The response lacks a verified usage receipt")
        usage = reconcile_response(self.ledger, self.run, seq, response.json())
        entry.update(state="settled", inputs=usage.inputs, outputs=usage.outputs, cached=usage.reads,
                     response_sha256=sha256(response.content).hexdigest())
        return response

    def proof(self):
        if self.suspended or not self.calls or not self.usage:
            raise BudgetStop("A verified fresh Luna run is required")
        if (any(row.get("state") != "settled" for row in self.calls)
                or any(row.get("resolved_model") != LUNA or row.get("service_tier") != "default"
                       for row in self.usage)):
            raise BudgetStop("Unconfirmed live usage")
        totals = {}
        for wire, field in (("inputs","input_tokens"), ("outputs","output_tokens"),
                            ("cached","cached_input_tokens")):
            total = sum(r[wire] for r in self.calls)
            if total != sum(r.get(field) or 0 for r in self.usage):
                raise BudgetStop("Gateway and transport totals differ")
            totals[field] = total
        totals["total_tokens"] = totals["input_tokens"] + totals["output_tokens"]
        n = len(self.calls)
        return dict(requests=n, transmissions=n, successful_responses=n, totals=totals,
                    policy=dict(model=LUNA,document_sha256=self.ledger.document,provider="openai",
                                decision_required=True,cache=False,prompt_cache="default",
                                bounded_corrections=True,workers=1,standard_fallback=False))
