"""One bounded correction of a malformed point edit, before all evidence checks."""
import json

from pydantic import ValidationError

from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from adaptive_document_agent.services.llm.request_priority import optional_requests
from adaptive_document_agent.services.llm.structured import repair_extra_null_fields

from .brief_table_revision import repair_oversized_tables
from .presentation_budget_output import complete_budget_output


def _shape_errors(error, schema):
    """Only schema-owned names and validator codes may enter the diagnostic."""
    if not isinstance(error.__cause__, ValidationError):
        return [{"field": "response", "error": "invalid_json"}]
    spec = schema.model_json_schema()
    fields = {key for node in [spec, *spec.get("$defs", {}).values()]
              for key in node.get("properties", {})}
    issues = []
    for issue in error.__cause__.errors(include_url=False, include_input=False, include_context=False)[:8]:
        path = ".".join(str(k) if k in fields or isinstance(k, int) else "?" for k in issue["loc"])
        issues.append({"field": path or "response", "error": issue["type"]})
    return issues


def recover_revisions(gateway, result, error, schema, messages, blocks, cancelled):
    """Regenerate only the requested revisions from the original narrowed evidence.

    Do not accept pieces of the invalid object. The caller still binds every
    point, checks exact figures and submits the final draft for independent review.
    """
    receipt = {"issues": _shape_errors(error, schema), "outcome": "failed"}
    try:
        if (getattr(getattr(gateway, "settings", None), "stop_on_first_error", False)
                or getattr(error.response.usage, "finish_reason", None) == "length"):
            receipt["outcome"] = "no_retry"
            raise error
        cleaned = repair_extra_null_fields(error.response.text, schema)
        if cleaned is not None:
            receipt["outcome"] = "removed_extra_nulls"
            return cleaned[0]
        with optional_requests():
            try:
                revised = repair_oversized_tables(gateway, error, schema, blocks, cancelled)
            except LLMStructuredOutputError as exc:
                # Rejection by the table-specific guard permits one new edit.
                # A failed table repair has already used its allowance.
                if exc is not error:
                    raise
            else:
                receipt["outcome"] = "reflowed_comparison"
                return revised
            instruction = (
                "The prior edit did not satisfy the response schema. Return one complete JSON object "
                "for the requested point keys only. Use the original evidence below, never infer a "
                "missing fact. Check the exact required fields, maximum lengths and list sizes. "
                "Include only the source blocks that support this point. Preserve the decision and "
                "its material conditions. Omit undeclared fields. Schema checks: "
                + json.dumps(receipt["issues"], separators=(",", ":")))
            corrected = [dict(messages[0], content=messages[0]["content"] + "\n" + instruction),
                         *messages[1:]]
            changes = complete_budget_output(
                gateway, corrected, schema, {}, audit_key="revision_correction", token_limits=(8000,),
                stage="report", cancelled=cancelled)
            receipt["outcome"] = "regenerated"
            return changes
    except LLMStructuredOutputError as failure:
        if failure is not error:
            receipt["retry_issues"] = _shape_errors(failure, schema)
        raise
    finally:
        result.validation_warnings.append(ValidationIssue(
            code="decision_revision_schema_check", stage="report",
            severity="warning" if receipt["outcome"] in {"failed", "no_retry"} else "info",
            message=json.dumps(receipt, ensure_ascii=False)))
