"""Generate complete insight batches, splitting only truncated requests."""

import json
from collections.abc import Iterator
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event, Lock

from adaptive_document_agent.models import Insight
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.utils.ids import stable_id

from .prompting import untrusted_document_message


MAX_RESULTS = 6
MAX_PAYLOAD_CHARS = 32_000


def _batches(records: list[dict]) -> Iterator[list[dict]]:
    """Keep each calculation and its source context intact, including large ones."""
    batch, size = [], 2
    for record in records:
        length = len(json.dumps(record, ensure_ascii=False))
        if batch and (len(batch) >= MAX_RESULTS or size + length + 2 > MAX_PAYLOAD_CHARS):
            yield batch
            batch, size = [], 2
        batch.append(record)
        size += length + (2 if len(batch) > 1 else 0)
    if batch:
        yield batch


def generate_batches(gateway: LLMGateway, records: list[dict], schema: type,
                     prompt: str) -> Iterator[tuple[list[str], list[Insight]]]:
    """Reuse successful gateway cache entries; never salvage partial JSON.

    A length failure bisects only its complete result records. A singleton is
    the recovery boundary: surface its failure rather than loop, drop evidence,
    switch providers, or substitute unsupported prose.
    """
    instructions = (prompt + "\nThis request is one bounded batch. Return at most one insight per supplied "
                    "result, merging related results when useful. Use unique insight IDs containing linked "
                    "task IDs. Keep evidence empty in the output: Python attaches the validated source "
                    "evidence. Cite supported drivers using driver_quote and driver_source_page. "
                    "Do not repeat source_context, input_observations or result dictionaries in the output. "
                    "Retain essential scope and caveats; optional unsupported fields must be null.")

    cancelled = Event()

    def request(batch: list[dict], depth: int = 0):
        if cancelled.is_set():
            raise CancelledError('Insight batch generation cancelled')
        ids = [record["task_id"] for record in batch]
        try:
            generated = gateway.generate_structured(
                [{"role": "system", "content": instructions},
                 untrusted_document_message(json.dumps(batch, ensure_ascii=False))],
                schema, stage="insight", cancelled=cancelled, request_metadata={
                    "chunk_id": stable_id("insight-batch", *ids), "recovery_depth": depth,
                },
            ).insights
        except LLMStructuredOutputError as exc:
            if getattr(getattr(gateway, "settings", None), "stop_on_first_error", False):
                raise
            if not exc.response.usage or exc.response.usage.finish_reason != "length":
                raise
            if len(batch) == 1:
                raise LLMStructuredOutputError(
                    f"{exc} Insight generation still exceeded the output limit for one complete "
                    f"result ({ids[0]}); batch recovery cannot split its evidence further.",
                    response=exc.response,
                ) from exc
            midpoint = len(batch) // 2
            yield from request(batch[:midpoint], depth + 1)
            yield from request(batch[midpoint:], depth + 1)
            return
        yield ids, generated

    batches = list(_batches(records))
    workers = min(getattr(gateway, 'discovery_workers', 1), len(batches))
    if workers <= 1:
        for batch in batches:
            yield from request(batch)
        return
    # Independent cloud batches overlap, but output stays in source order.
    # Gateway admission remains shared with every other pipeline stage.
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix='insight-writing')
    failures, failure_lock = [], Lock()
    def collect(batch):
        try:
            return list(request(batch))
        except BaseException as exc:
            with failure_lock:
                if not failures:
                    failures.append(exc)
                cancelled.set()
            raise
    futures = [pool.submit(collect, batch) for batch in batches]
    try:
        for future in futures:
            try:
                values = future.result()
            except BaseException:
                # A neighbour cancelled by a privacy/transport failure must
                # not mask that original cause with a CancelledError.
                if failures:
                    raise failures[0]
                raise
            yield from values
    finally:
        cancelled.set()
        for future in futures:
            future.cancel()
        pool.shutdown(wait=True, cancel_futures=True)
