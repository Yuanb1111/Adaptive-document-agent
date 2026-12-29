"""Insight, report, and complete pipeline result models."""

from typing import Literal

from pydantic import BaseModel, Field

from .analysis import AnalysisCandidate, AnalysisResult, AnalysisTask, CandidateScore
from .chart import ChartPlan
from .document import DocumentProfile, ParsedDocument
from .evidence import SourceEvidence
from .executive_brief import ExecutiveBrief
from .observation import Observation
from .presentation import PresentationPlan, PresentationTopicSelection
from .validation import ValidationIssue
from .customization import RequirementCheck
from .outline import GuidedReport


class Insight(BaseModel):
    id: str
    title: str
    narrative: str
    kind: Literal["reported_fact", "calculated_result", "interpretation"]
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence: list[SourceEvidence] = Field(default_factory=list)
    result_ids: list[str] = Field(default_factory=list)
    metric: str | None = None
    movement: str | None = None
    driver: str | None = None
    driver_quote: str | None = None
    driver_source_page: int | None = None
    implication: str | None = None
    watch_item: str | None = None


class ReportSection(BaseModel):
    title: str
    purpose: str
    insight_ids: list[str] = Field(default_factory=list)


class ReportPlan(BaseModel):
    title: str = "Adaptive Document Analysis"
    sections: list[ReportSection] = Field(default_factory=list)


class PipelineResult(BaseModel):
    # Unknown for older saved results; never stamp the current version on load.
    pipeline_version: str | None = None
    pipeline_state: Literal['complete', 'partial'] = 'complete'
    retry_from: Literal['candidate_scoring', 'reporting'] | None = None
    failed_stage: str | None = None
    failure_details: dict[str, object] = Field(default_factory=dict)
    document: ParsedDocument
    profile: DocumentProfile
    observations: list[Observation] = Field(default_factory=list)
    candidates: list[AnalysisCandidate] = Field(default_factory=list)
    candidate_scores: list[CandidateScore] = Field(default_factory=list)
    analysis_plan: list[AnalysisTask] = Field(default_factory=list)
    analysis_results: list[AnalysisResult] = Field(default_factory=list)
    insights: list[Insight] = Field(default_factory=list)
    report_plan: ReportPlan = Field(default_factory=ReportPlan)
    presentation_plan: PresentationPlan | None = None
    presentation_topics: PresentationTopicSelection | None = None
    executive_brief: ExecutiveBrief | None = None
    # Approved alternative publication, kept separate from immutable upstream reviews.
    decision_edition: dict[str, object] | None = Field(default=None, exclude_if=lambda v: v is None)
    guided_report: GuidedReport | None = Field(default=None, exclude_if=lambda v: v is None)
    report_markdown: str = ""
    charts: list[ChartPlan] = Field(default_factory=list)
    validation_warnings: list[ValidationIssue] = Field(default_factory=list)
    llm_usage: list[dict[str, object]] = Field(default_factory=list)
    timings_ms: dict[str, int] = Field(default_factory=dict)
    stage_details_ms: dict[str, int] = Field(default_factory=dict)
    pipeline_total_ms: int | None = None
    export_timings_ms: dict[str, int] = Field(default_factory=dict)
    finalization: dict[str, object] | None = None
    presentation_export_trace: list[dict[str, object]] = Field(default_factory=list)
    presentation_slide_counts: dict[str, int] = Field(default_factory=dict)
    customization_report: list[RequirementCheck] = Field(default_factory=list)
