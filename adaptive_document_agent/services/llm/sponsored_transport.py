"""One request-owned LiteLLM transport. No process-wide patches or SDK keys."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import json
import sqlite3
from uuid import uuid4

import httpx

from .config import ProviderName
from .credentials import DEFAULT_ENDPOINTS
from .document_budget import BudgetStop, InsufficientFunds, PRICE_VERSION, USD
from .exceptions import DocumentBudgetExceeded, LLMConfigurationError
from .sponsored import ledger_for, retain_for_review, route
from .text_meter import reconcile_response, reserve_text

# Only this placeholder goes through provider plugins, SDK logging and caches.
PLACEHOLDER = "sponsored-request"
_ENDPOINT = DEFAULT_ENDPOINTS[ProviderName.OPENAI]
_FIELDS = {"model", "messages", "max_tokens", "max_completion_tokens", "response_format",
           "stream", "n", "reasoning_effort", "service_tier", "prompt_cache_key", "store"}


class FundedTransport(httpx.BaseTransport):
    def __init__(self, settings, stage, operation, *, transport=None, retry=False):
        self.ledger = ledger_for(settings)
        self._key = settings.api_key
        self.stage, self.operation = stage, operation
        self.model = route(stage, operation)
        self.transport = transport or httpx.HTTPTransport(retries=0, trust_env=False)
        self.retry = retry
        self.blocked = None
        self.usage = None
        self._sent = False

    def handle_request(self, request):
        try:
            if (self._sent or request.method != "POST" or str(request.url) != _ENDPOINT + "/chat/completions"
                    or request.headers.get("host") != "api.openai.com"):
                raise BudgetStop("Unapproved destination or automatic retry")
            payload = json.loads(request.content)
            if (set(payload) - _FIELDS or payload.get("model") != self.model or payload.get("store")
                    or ("max_tokens" in payload and "max_completion_tokens" in payload)):
                raise BudgetStop("Unapproved model or request parameters")
            run = uuid4().hex
            # Reviewer inputs consist of vocabulary, selected findings or page
            # claims. The encoded packet limit leaves >72k for schema framing.
            reserve_text(self.ledger, run, 1, "B", self.stage, self.operation, payload,
                         protected=retain_for_review(self.stage), packet_bytes=200_000,
                         essential=not self.retry and self.operation != "format_repair")
            self._sent = True
            request.headers["authorization"] = "Bearer " + self._key.get_secret_value()
            try:
                response = self.transport.handle_request(request)
            finally:
                request.headers.pop("authorization", None)
            if response.is_success:
                try:
                    response.read()
                    reply = response.json()
                    if reply.get("model") != self.model:
                        raise BudgetStop("Could not verify returned model")
                    self.usage = reconcile_response(self.ledger, run, 1, reply)
                except Exception:
                    response.close()
                    raise
            return response
        except (BudgetStop, sqlite3.Error, ValueError, TypeError, AttributeError, KeyError) as exc:
            self.blocked = exc if isinstance(exc, BudgetStop) else BudgetStop("Unable to verify the spending ledger")
            raise self.blocked from None

    def close(self):
        self.transport.close()
        self._key = None


@contextmanager
def funded_client(settings, stage, operation, timeout, *, retry):
    from openai import OpenAI

    guard = FundedTransport(settings, stage, operation, retry=retry)
    # LiteLLM may wrap transport errors. Make an admission failure terminal,
    # including when the installed version ignores a supplied request client.
    with httpx.Client(transport=guard, follow_redirects=False, timeout=timeout, trust_env=False) as http:
        client = OpenAI(api_key=PLACEHOLDER, base_url=_ENDPOINT, max_retries=0, http_client=http)
        try:
            yield {"client": client}, guard
            if guard.usage is None:
                raise LLMConfigurationError("Missing a verified Standard usage receipt.")
        finally:
            if isinstance(guard.blocked, InsufficientFunds):
                raise DocumentBudgetExceeded(
                    "This request would exceed the available PDF budget. "
                    "The US$5 limit includes retries and outstanding reservations.") from None
            if guard.blocked:
                raise LLMConfigurationError("Shared analysis stopped. " + str(guard.blocked)) from None


def apply_receipt(usage, counters):
    model = usage.model
    low, high = counters.price(model), counters.price(model, conservative=True)
    output = low - replace(counters, outputs=0).price(model)
    usage.cost_currency = "USD"
    usage.estimated_cost = low / USD
    usage.cost_details = dict(
        status="estimated", currency="USD", price_version=PRICE_VERSION,
        source="https://developers.openai.com/api/docs/pricing/",
        estimated_cost_min=low / USD, estimated_cost_max=high / USD,
        input_cost_min=(low - output) / USD, input_cost_max=(high - output) / USD,
        output_cost_min=output / USD, output_cost_max=output / USD,
        basis="Standard text. Missing cache writes are reserved at the default write rate.",
    )
