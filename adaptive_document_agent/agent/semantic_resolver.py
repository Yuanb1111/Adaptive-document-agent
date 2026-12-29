"""Conservative metric, period, and unit semantic resolution."""

import json
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, Field

from adaptive_document_agent.models.entity import SemanticMapping
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.output_budget import CompletionBudget

from .prompting import load_prompt, untrusted_document_message


class SemanticResolution(BaseModel):
    mappings: list[SemanticMapping] = Field(default_factory=list)


class SemanticResolutionRecovery(SemanticResolution):
    """Smaller conservative assignment after an output-limit failure."""


def _mapping_size(name: str) -> int:
    """Plan space for the mapping fields and the literal term, in tokens."""
    return 32 + (len(name.encode("utf8")) + 3) // 4


def _serial_assignments(names: list[str]) -> Iterator[list[str]]:
    """Bound the expected reply while avoiding extra copies of the source context."""
    batch, size = [], 0
    for name in names:
        cost = _mapping_size(name)
        if batch and size + cost > 8192:
            yield batch
            batch, size = [], 0
        batch.append(name)
        size += cost
    if batch:
        yield batch


class SemanticResolver:
    def __init__(self, gateway: LLMGateway | None = None) -> None:
        self.gateway = gateway

    def resolve_metrics(self, names: list[str], *, context: str = "") -> list[SemanticMapping]:
        unique = list(dict.fromkeys(name.strip() for name in names if name.strip()))
        if not unique:
            return []
        if not self.gateway:
            return [SemanticMapping(original_name=name, canonical_name=None, confidence=0.5, reason="No semantic model configured; original preserved.") for name in unique]
        workers = getattr(self.gateway, "discovery_workers", 1)
        batch_size = self.gateway.settings.semantic_batch_size if isinstance(self.gateway, LLMGateway) else 96
        if self._bounded_serial():
            return [mapping for batch in _serial_assignments(unique)
                    for mapping in self._resolve_batch(batch, context=context, vocabulary=unique)]
        if workers > 1 and len(unique) > batch_size:
            # Every request sees the complete vocabulary and the same evidence
            # context, but emits mappings only for its assigned terms. Bound
            # both concurrency and response size without dropping any terms.
            batches = [unique[start:start + batch_size] for start in range(0, len(unique), batch_size)]
            with ThreadPoolExecutor(max_workers=min(workers, len(batches)), thread_name_prefix="semantic") as pool:
                responses = list(pool.map(
                    lambda batch: self._resolve_batch(batch, context=context, vocabulary=unique), batches,
                ))
            return [mapping for response in responses for mapping in response]
        return self._resolve_batch(unique, context=context)

    def _bounded_serial(self) -> bool:
        return (isinstance(self.gateway, LLMGateway) and self.gateway.routes_targeted_reviews
                and self.gateway.discovery_workers == 1 and not self.gateway.settings.stop_on_first_error)

    def _resolve_batch(self, unique: list[str], *, context: str, vocabulary: list[str] | None = None,
                       split_depth: int = 0) -> list[SemanticMapping]:
        try:
            return self._request_batch(unique, context=context, vocabulary=vocabulary,
                                       recovery=split_depth > 0)
        except LLMStructuredOutputError as exc:
            # Truncated reasoning/output cannot be repaired as JSON. Retry a
            # smaller assignment, preserving all terms and the shared context.
            # Never turn provider, privacy or ordinary schema errors into splits.
            usage = exc.response.usage
            if not usage or usage.finish_reason != 'length' or len(unique) < 2 or split_depth >= 2:
                raise
            middle = len(unique) // 2
            shared = vocabulary or unique
            return [mapping for batch in (unique[:middle], unique[middle:])
                    for mapping in self._resolve_batch(batch, context=context, vocabulary=shared,
                                                       split_depth=split_depth + 1)]

    def _request_batch(self, unique: list[str], *, context: str, vocabulary: list[str] | None,
                       recovery: bool = False) -> list[SemanticMapping]:
        payload = "Context:\n" + context[:12_000]
        options = {}
        instructions = load_prompt("semantic_resolution.txt")
        if self._bounded_serial():
            # Request capacity follows the assigned output, not the much longer
            # shared input. The transport still reserves the full enforced limit.
            limit = max(3072, 1024 + sum(_mapping_size(name) for name in unique))
            options["budget"] = CompletionBudget(total_ceiling=limit)
            # Each term appears once. Keep the unassigned terms for distinguishing
            # related concepts, including on a smaller truncation recovery.
            assigned = set(unique)
            others = [name for name in vocabulary or () if name not in assigned]
            payload += "\n" + json.dumps(dict(reference_only=others, assigned_names=unique),
                                          ensure_ascii=False, separators=(",", ":"))
            instructions += (
                "\nReturn one mapping for each assigned_names entry. Copy each original_name exactly. "
                "Use reference_only to distinguish similar terms, never as additional assignments. "
                "Omit reason unless needed to explain ambiguity or a distinction. Keep it brief.")
        else:
            if vocabulary:
                payload += "\nComplete document metric vocabulary (reference only):\n" + "\n".join(vocabulary)
                instructions += (
                    "\nReturn mappings only for the assigned Metric names. Use the complete vocabulary "
                    "to distinguish related terms; do not merge distinct meanings. Reasons: at most one short sentence. "
                    "Do not repeat source context or the whole vocabulary in your answer.")
            payload += "\nMetric names:\n" + "\n".join(f"- {name}" for name in unique)
        response = self.gateway.generate_structured(
            [
                {"role": "system", "content": instructions},
                untrusted_document_message(payload),
            ],
            SemanticResolutionRecovery if recovery else SemanticResolution,
            stage="semantic",
            **options,
        )
        by_original = {mapping.original_name: mapping for mapping in response.mappings}
        # A shared unit cannot erase an explicit source measure qualifier.
        # Retain uncertainty rather than deciding a replacement semantic name.
        for name, mapping in list(by_original.items()):
            source = name.casefold()
            canonical = (mapping.canonical_name or '').casefold()
            capacity = ('capacity', '产能', '產能')
            actual = ('actual production', 'production volume', 'production output', '产量', '產量')
            if canonical and (
                    any(term in source for term in capacity) and not any(term in canonical for term in capacity)
                    or any(term.replace(' ', '') in source.replace(' ', '') for term in actual)
                    and any(term in canonical for term in capacity)):
                by_original[name] = mapping.model_copy(update={'canonical_name': None,
                    'reason': 'Canonical mapping loses or changes an explicit source measure qualifier; original retained.'})
        return [by_original.get(name, SemanticMapping(original_name=name, confidence=0.0, reason="Model omitted this term.")) for name in unique]

    @staticmethod
    def normalize_period(value: str | None) -> str | None:
        if not value:
            return None
        cleaned = " ".join(value.strip().split())
        match = re.fullmatch(r"(?i)(?:FY\s*)?((?:19|20)\d{2})", cleaned)
        return match.group(1) if match else cleaned
