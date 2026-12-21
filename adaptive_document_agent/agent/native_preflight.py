"""Check the application's native response shapes before reading the PDF."""
from adaptive_document_agent.services.llm import LLMGateway


def preflight_native_requests(gateway: LLMGateway) -> None:
    """Construct no prompt. Never open an endpoint, inspect credentials or infer content."""
    if gateway.settings.stop_on_first_error and gateway.supports_strict_schema("discovery"):
        from .source_check_references import single_read_schema
        from .source_coverage import SourceCoverageFinding

        # Both single-key and multiple-key references occur in source checks.
        blocks = {"p1_q1": {"text": "A"}}
        single_read_schema(SourceCoverageFinding, blocks, native=True).wire_schema()
        blocks["p1_q2"] = {"text": "B"}
        single_read_schema(SourceCoverageFinding, blocks, native=True).wire_schema()
    if gateway.supports_strict_schema("planner"):
        from .strict_scoring import scoring_schema
        from .value_scorer import _batch_capacity

        scoring_schema([f"c{i+1}" for i in range(_batch_capacity(gateway))]).wire_schema()
    if gateway.supports_strict_schema("presentation"):
        from .chart_interpretation import preflight_exhibit_schema

        preflight_exhibit_schema()
