"""User-facing and structured exports without losing raw values or evidence."""

import csv
import io
import hashlib
import json
from collections.abc import Callable
from copy import deepcopy
from time import perf_counter

from pathlib import Path

from adaptive_document_agent.models import PipelineResult

from .pdf_export import build_report_pdf
from .pptx_export import build_presentation
from .presentation_preflight_report import PreflightQAError, PreflightReport


def export_markdown(result: PipelineResult) -> bytes:
    return result.report_markdown.encode("utf-8")


def export_json(result: PipelineResult, *, pptx_export_diagnostics: dict | None = None) -> bytes:
    """Serialize analysis and optional findings from the current PPT export attempt."""
    from .llm.costs import summarize_usage
    data = result.model_dump(mode="json")
    data["llm_cost_summary"] = summarize_usage(result.llm_usage)
    if pptx_export_diagnostics is not None:
        data["pptx_export_diagnostics"] = pptx_export_diagnostics
    return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")


def export_csv(result: PipelineResult) -> bytes:
    stream = io.StringIO(newline="")
    fields = ["id", "metric_original", "metric_canonical", "value", "raw_value", "period", "entity", "dimensions", "unit", "raw_unit", "unit_scale", "currency", "confidence", "pages"]
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    for item in result.observations:
        writer.writerow(
            {
                "id": item.id,
                "metric_original": item.metric_original,
                "metric_canonical": item.metric_canonical,
                "value": item.value,
                "raw_value": item.raw_value,
                "period": item.period,
                "entity": item.entity,
                "dimensions": item.model_dump_json(include={"dimensions"}),
                "unit": item.unit,
                "raw_unit": item.raw_unit,
                "unit_scale": item.unit_scale,
                "currency": item.currency,
                "confidence": item.confidence,
                "pages": ",".join(str(page) for page in sorted({source.page for source in item.evidence})),
            }
        )
    return stream.getvalue().encode("utf-8-sig")


def export_pptx(
    result: PipelineResult,
    template_path: str | Path | None = None,
    *,
    force: bool = False,
    renderer=None,
    visual_cache: dict | None = None,
    build_cache: dict | None = None,
    artwork: bytes | None = None,
    source_pdf: bytes | None = None,
) -> bytes:
    return export_pptx_with_report(result, template_path, force=force, renderer=renderer, visual_cache=visual_cache,
                                   build_cache=build_cache, artwork=artwork, source_pdf=source_pdf).payload


def export_pptx_with_report(
    result: PipelineResult,
    template_path: str | Path | None = None,
    *,
    force: bool = False,
    renderer=None,
    visual_cache: dict | None = None,
    build_cache: dict | None = None,
    artwork: bytes | None = None,
    source_pdf: bytes | None = None,
    progress: Callable[[str], None] | None = None,
):
    """Financial QA, native generation, then strict local rendered validation.

    ``force`` retains its legacy financial-QA meaning; it never bypasses native
    preflight or visual verification. The raw builder is not a verified export API.
    """
    from .qa_reporter import CriticalQAError, run_comprehensive_qa
    from .pipeline_completion import require_valid_evidence
    from .presentation_visual_qa import verify_presentation
    from .presentation_artwork import validate_artwork
    artwork = validate_artwork(artwork)

    # Automatic QA repair loop:
    # Presentation Plan -> Claim Validation -> Repair contradictory wording -> Revalidate -> Export only if valid.
    started = perf_counter()
    notify = progress or (lambda _: None)
    from .company_summary import require_verified_introduction
    require_verified_introduction(result)
    require_valid_evidence(result)
    notify("Checking PowerPoint evidence")
    from adaptive_document_agent.agent.presentation_plan_recovery import PresentationPlanRecovery
    from .finalization import assert_stable
    assert_stable(result)
    if result.finalization is None:
        PresentationPlanRecovery().recover_missing_plan(result)
    from .source_scope_completeness import prepare_cached_source_scopes
    prepare_cached_source_scopes(result)
    from .presentation_claim_evidence import prepare_presentation_claims
    prepare_presentation_claims(result)
    qa = run_comprehensive_qa(result, auto_repair=result.finalization is None and not result.guided_report)
    assert_stable(result)
    qa_finished = perf_counter()
    if (not force or result.finalization is not None or result.guided_report) and qa.has_critical_errors:
        reasons = "\n - ".join(e.message for e in qa.critical_errors)
        raise CriticalQAError(f"PowerPoint export blocked due to critical QA errors:\n - {reasons}", financial_report=qa)

    preflight_report = PreflightReport()
    try:
        notify("Building PowerPoint")
        # Cache only native generation. Financial QA above ALWAYS runs; rendered
        # QA below still checks its own content + renderer + policy fingerprint.
        template_digest = None
        cache_key = None
        if build_cache is not None:
            from .pptx_export import _resolve_template_path
            template_digest = hashlib.sha256(_resolve_template_path(template_path).read_bytes()).hexdigest()
            cache_key = _build_cache_key(result, template_digest, artwork, source_pdf)
        cached = build_cache.get(cache_key) if build_cache is not None else None
        # Old bytes-only entries cannot recover findings removed by sanitization.
        # Rebuild them rather than silently returning an incomplete QA report.
        build_cache_hit = (isinstance(cached, tuple) and len(cached) == 2
                           and isinstance(cached[0], bytes) and isinstance(cached[1], PreflightReport))
        if build_cache_hit:
            payload, preflight_report = deepcopy(cached)
        if not build_cache_hit:
            payload = build_presentation(result, template_path=template_path, artwork=artwork, source_pdf=source_pdf,
                                         preflight_report=preflight_report)
        if preflight_report.errors:
            raise PreflightQAError(preflight_report)
        assert_stable(result)
        build_finished = perf_counter()
        notify("Rendering and checking PowerPoint layout")
        verified = verify_presentation(payload, renderer=renderer, cache=visual_cache)
        from .customization_checks import mark_customization_export_verified
        mark_customization_export_verified(result, verified.payload)
        if build_cache is not None:
            build_cache.clear()
            # QA/build may have repaired the plan in-place. Key the final state.
            build_cache[_build_cache_key(result, template_digest, artwork, source_pdf)] = (payload, deepcopy(preflight_report))
        verified.build_cache_hit = build_cache_hit
        verified.preflight_report = preflight_report
        verified.timings_ms = {
            "financial_qa": round((qa_finished - started) * 1000),
            "ppt_build": round((build_finished - qa_finished) * 1000),
            "rendered_qa": round((perf_counter() - build_finished) * 1000),
            "ppt_export_total": round((perf_counter() - started) * 1000),
        }
        assert_stable(result)
        return verified
    except Exception as exc:
        # Preserve original exception types for existing callers, while carrying
        # findings through later geometry, brand, save, or rendered QA failures.
        exc.financial_report = qa
        exc.preflight_report = preflight_report if preflight_report.completed or preflight_report.issues else None
        raise


def _build_cache_key(result: PipelineResult, template_digest: str, artwork: bytes | None = None,
                     source_pdf: bytes | None = None) -> tuple[str, str, str]:
    # Bump the version when generation rules change. All facts, source evidence,
    # narrative, charts, warnings and plan fields participate in invalidation.
    content = result.model_dump_json(exclude={"llm_usage", "timings_ms", "stage_details_ms", "pipeline_total_ms", "export_timings_ms", "customization_report"}).encode()
    from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION, PRESENTATION_VERSION
    image_digest = hashlib.sha256(source_pdf).digest() if source_pdf is not None else b""
    return (f"{PRESENTATION_VERSION}:{PIPELINE_VERSION}", template_digest,
            hashlib.sha256(content + b"\0" + (artwork or b"") + b"\0" + image_digest).hexdigest())


def export_pdf(result: PipelineResult) -> bytes:
    return build_report_pdf(result)
