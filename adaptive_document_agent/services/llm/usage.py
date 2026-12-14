"""Provider usage metadata."""

from pydantic import BaseModel, Field


def attempt_metadata(attempts: list[dict]) -> list[dict]:
    """Keep diagnostic fields only, never arbitrary provider error details or bodies."""
    allowed = {'attempt', 'started_at', 'completed_at', 'kind', 'latency_ms', 'status',
               'error_type', 'http_status', 'requested_service_tier', 'service_tier',
               'reasoning_parameters', 'compatibility_downgrade'}
    return [{k: v for k, v in row.items() if k in allowed} for row in attempts]


class LLMUsage(BaseModel):
    provider: str
    model: str
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int | None = Field(default=None, ge=0)
    estimated_cost: float | None = Field(default=None, ge=0)
    resolved_model: str | None = None
    requested_service_tier: str | None = None
    service_tier: str | None = None
    started_at: str | None = None
    completed_at: str | None = None
    cached_input_tokens: int | None = Field(default=None, ge=0)
    uncached_input_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    finish_reason: str | None = None
    thinking_mode: str | None = None
    reasoning_policy: dict = Field(default_factory=dict)
    request_chars: int | None = Field(default=None, ge=0)
    response_chars: int | None = Field(default=None, ge=0)
    cost_currency: str | None = None
    cost_details: dict = Field(default_factory=dict)

