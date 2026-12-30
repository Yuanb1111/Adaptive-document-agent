"""Shared PDF intake and evidence controls for an explicitly selected research brief."""
from time import perf_counter

from adaptive_document_agent.extraction.chart_growth_evidence import chart_growth_observations
from adaptive_document_agent.extraction.observation_extractor import ObservationExtractor
from adaptive_document_agent.extraction.pdf_parser import PDFParser
from adaptive_document_agent.models import DocumentProfile, PipelineResult
from adaptive_document_agent.models.customization import ReportRequirement
from adaptive_document_agent.models.outline import GuidedReport, ReportOutline
from adaptive_document_agent.services.financial_normalizer import FinancialNormalizer
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from adaptive_document_agent.services.presentation_requirements import apply_presentation_budget
from adaptive_document_agent.utils.hashing import sha256_bytes
from adaptive_document_agent.utils.pipeline_version import PIPELINE_VERSION
from adaptive_document_agent.utils.timing import record_timing
from adaptive_document_agent.validation.extraction_validator import ExtractionValidator

from .publication import publish
from .reading import Reading
from .review import compose_and_review
from .routing import locate
from .rows import row_choices


def analyse(orchestrator, file, *, outline, focus, scope, budget, progress, state):
    gateway = orchestrator.gateway
    if gateway is None:
        raise ValueError("Research requires a configured LLMGateway")
    outline = ReportOutline.model_validate(outline.model_dump())
    if (len(outline.sections) > budget.body_slides or not budget.introduction_slides
            or sum(s.kind == "evidence" for s in outline.sections) > budget.analysis_slides):
        raise ValueError("The selected report outline exceeds the presentation budget")
    started = perf_counter()
    raw = bytes(file) if isinstance(file, (bytes, bytearray)) else file.read()
    if scope and scope.document_sha256 != sha256_bytes(raw):
        raise ValueError("The confirmed analysis scope does not belong to this PDF")
    ranges = [(r.start_page, r.end_page) for r in scope.page_ranges] if scope else []
    selected = {p for start, end in ranges for p in range(start, end + 1)} if scope else None
    progress("Reading PDF and extracting original tables for the requested research questions")
    timings = {}
    with record_timing(timings, "pdf_ingestion_and_tables"):
        document = PDFParser().parse(raw, table_pages=selected,
                                     table_workers=getattr(gateway, "table_workers", 1))
        if scope and (document.page_count != scope.page_count or not selected or
                      any(not 1 <= start <= end <= document.page_count for start, end in ranges)):
            raise ValueError("The confirmed analysis scope is invalid")
        orchestrator._reconstruct_tables(document)
    pages = sorted(selected) if scope else list(range(1, document.page_count + 1))
    report = GuidedReport(outline=outline, scope=pages)
    instructions = f"{outline.name}\n{outline.audience}\n输出语言为简体中文。\n{focus or ''}"
    requirements = apply_presentation_budget(None, instructions, budget)
    requirements.items.append(ReportRequirement(id="outline_language", kind="output_language",
        request_quote="输出语言为简体中文。", description="使用简体中文撰写研究报告和演示文稿。",
        language=outline.language, language_scope="all"))
    profile = DocumentProfile(document_purpose=outline.audience, analysis_focus=focus,
        report_requirements=requirements, analysis_page_ranges=ranges or [(1, document.page_count)],
        important_sections=list(dict.fromkeys(s.title.strip() for s in document.outline
                           if any(s.start_page <= p <= s.end_page for p in pages))))
    result = PipelineResult(document=document, profile=profile, guided_report=report,
                            pipeline_version=PIPELINE_VERSION, pipeline_state="partial")
    state.update(result=result, timings=timings)
    stage = "extraction"
    try:
        progress("Extracting structured observations and binding numeric cells to original physical rows")
        with record_timing(timings, stage):
            if any(p.table_extraction_status != "processed" for p in document.pages if p.page_number in pages):
                raise ValueError("Incomplete table extraction in the requested scope")
            raw_values = ObservationExtractor().extract(document, page_ranges=profile.analysis_page_ranges)
            raw_values = chart_growth_observations(document, raw_values)
            if scope:
                raw_values = [o for o in raw_values if all(e.page in selected for e in o.evidence)]
            result.observations = FinancialNormalizer.normalize_observations(raw_values)
            validation = ExtractionValidator().validate(result.observations)
            result.validation_warnings.extend(validation.issues)
            if not validation.valid:
                raise ValueError("Original table evidence did not pass extraction checks")
            reading = Reading(document, pages)
            rows = row_choices(document, result.observations)
        stage = "document_discovery"
        with record_timing(timings, stage):
            scopes = locate(gateway, result, reading, rows, progress)
        stage = "research_review"
        with record_timing(timings, stage):
            compose_and_review(gateway, result, reading, rows, scopes, progress)
        stage = "presentation_planning"
        progress("Checking presentation claims, source bindings and approved research pages")
        with record_timing(timings, stage):
            publish(result, reading, rows)
        result.pipeline_state = "complete"
    except (ValueError, LLMResponseError) as exc:
        result.failed_stage = stage
        result.failure_details = dict(component="GuidedReport", error_type=type(exc).__name__,
                                      message=str(exc)[:1200])
    finally:
        result.timings_ms = timings
        result.llm_usage = list(gateway.usage)
        result.pipeline_total_ms = int((perf_counter() - started) * 1000)
    return result
