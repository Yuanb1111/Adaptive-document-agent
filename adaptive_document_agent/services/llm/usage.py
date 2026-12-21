"""Provider usage metadata."""

from pydantic import BaseModel, Field


def request_error_category(exc: Exception) -> str | None:
    """Classify a bad request without persisting provider text, schema paths or values."""
    body = getattr(exc, "body", None)
    if not isinstance(body, dict) and (response := getattr(exc, "response", None)) is not None:
        try:
            body = response.json()
        except (AttributeError, ValueError, TypeError):
            body = None
    error = body.get("error", body) if isinstance(body, dict) else {}
    if not isinstance(error, dict):
        return None
    code = error.get("code") or getattr(exc, "code", None)
    param = error.get("param") or getattr(exc, "param", None)
    if code == "invalid_json_schema":
        return "schema"
    if code == "context_length_exceeded":
        return "context_limit"
    if isinstance(param, str) and param.split(".", 1)[0] == "response_format":
        return "response_format"
    if param in ("max_completion_tokens", "max_tokens", "max_output_tokens"):
        return "output_limit"
    return None


def attempt_metadata(attempts: list[dict]) -> list[dict]:
    """Keep diagnostic fields only, never arbitrary provider error details or bodies."""
    allowed = {'attempt', 'started_at', 'completed_at', 'kind', 'latency_ms', 'status',
               'error_type', 'http_status', 'requested_service_tier', 'service_tier',
               'reasoning_parameters', 'compatibility_downgrade'}
    return [{k: v for k, v in row.items() if k in allowed or
             (k == 'request_error_category' and v in ('schema', 'context_limit', 'response_format', 'output_limit'))}
            for row in attempts]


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

