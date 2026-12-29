"""Evidence-bound presentation narrative models."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .chart import ChartType
from .summary import SummaryReview, SummarySlidePage


PresentationSlideType = Literal[
    "cover",
    "company_overview",
    "executive_summary",
    "analysis",
    "discussion",
    "risks",
    "data_quality",
    "appendix",
]

PresentationLayout = Literal[
    "auto",
    "single",
    "two_up",
    "three_up",
    "hero_plus_supporting",
    "chart_with_data",
    "data_overview",
    "chart_plus_kpis",
    "chart_plus_commentary",
    "two_chart_comparison",
    "combo_chart",
    "table_plus_kpis",
    "single_metric_hero",
    "kpi_band",
]

PresentationSlideRole = Literal["overview", "deep_dive", "drivers", "watch_items", "risk", "methodology", "source_data"]

PresentationBlockRole = Literal["hero", "supporting", "kpi", "table", "commentary", "waterfall", "matrix", "horizon"]


class HorizonItem(BaseModel):
    """One source-quoted fact in a stock, flow and future comparison."""

    kind: Literal["stock", "flow", "future"]
    label: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=240)
    source_pages: list[int] = Field(min_length=1)
    source_quote: str = Field(min_length=1)
    observation_id: str = ""


class CompanyFact(BaseModel):
    """One source-supported fact shown on the company overview slide."""

    label: str
    value: str
    source_pages: list[int] = Field(default_factory=list)


class CompanySummaryItem(BaseModel):
    """A concise Summary claim with a literal supporting passage."""

    label: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=280)
    source_pages: list[int] = Field(min_length=1)
    source_quote: str = Field(min_length=1)


class CompanySummaryPage(BaseModel):
    """One model-selected part of the two-page company introduction."""

    title: str = Field(min_length=1, max_length=65)
    source_section: str = Field(min_length=1)
    items: list[CompanySummaryItem] = Field(min_length=1, max_length=4)


class CompanyProfile(BaseModel):
    """Source-only company or document identity selected by the planner."""

    name: str = ""
    one_line_description: str = ""
    industry: str = ""
    headquarters: str = ""
    listing_market: str = ""
    stock_code: str = ""
    offering_type: str = ""
    reporting_currency: str = ""
    document_type: str = ""
    track_record_period: str = ""
    products: list[str] = Field(default_factory=list, max_length=6)
    application_areas: list[str] = Field(default_factory=list, max_length=6)
    segments: list[str] = Field(default_factory=list, max_length=6)
    geographies: list[str] = Field(default_factory=list, max_length=6)
    business_model: str = ""
    customer_types: list[str] = Field(default_factory=list, max_length=6)
    market_position: str = ""
    listing_facts: list[str] = Field(default_factory=list, max_length=6)
    identity_state: Literal["UNRESOLVED", "PARTIALLY_RESOLVED", "RESOLVED"] = "UNRESOLVED"
    key_facts: list[CompanyFact] = Field(default_factory=list, max_length=8)
    source_pages: list[int] = Field(default_factory=list)
    field_source_pages: dict[str, list[int]] = Field(default_factory=dict)
    summary_overview: CompanySummaryPage | None = None
    summary_business: CompanySummaryPage | None = None
    summary_pages: list[SummarySlidePage] = Field(default_factory=list)
    summary_review: SummaryReview | None = None
    value_chain: list[CompanySummaryItem] = Field(default_factory=list, max_length=5)


class PresentationVisualBlock(BaseModel):
    """One evidence block placed by the deterministic slide compositor."""

    role: PresentationBlockRole
    title: str = ""
    chart_ids: list[str] = Field(default_factory=list, max_length=2)
    observation_ids: list[str] = Field(default_factory=list, max_length=30)
    insight_ids: list[str] = Field(default_factory=list, max_length=3)
    chart_type: ChartType | None = None
    matrix_dimension: str = ""
    horizon_items: list[HorizonItem] = Field(default_factory=list, max_length=3)


class PresentationSlide(BaseModel):
    """One narrative instruction whose facts must reference retained IDs."""

    id: str
    slide_type: PresentationSlideType
    title: str
    section_id: str = ""
    section_title: str = ""
    slide_role: PresentationSlideRole = "overview"
    layout: PresentationLayout = "auto"
    message: str = ""
    # A summary is a logical section which the renderer can paginate. Its
    # evidence capacity must not select or discard the model's chosen topics.
    bullets: list[str] = Field(default_factory=list, max_length=8)
    bullet_observation_ids: list[list[str]] = Field(default_factory=list, max_length=8)
    chart_ids: list[str] = Field(default_factory=list, max_length=3)
    observation_ids: list[str] = Field(default_factory=list, max_length=1440)
    insight_ids: list[str] = Field(default_factory=list, max_length=8)
    visual_blocks: list[PresentationVisualBlock] = Field(default_factory=list, max_length=4)
    source_pages: list[int] = Field(default_factory=list)
    theme_id: str = ""
    analytical_question: str = ""
    selection_reason: str = ""
    comparison_mode: Literal["context", "parallel", "like_for_like"] = "context"
    calculation_ids: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_single_page_capacity(self) -> "PresentationSlide":
        """Only the paginated summary can exceed the ordinary slide limits."""
        if self.slide_type != "executive_summary":
            if len(self.bullets) > 5 or len(self.bullet_observation_ids) > 5:
                raise ValueError("A non-summary slide supports at most five bullets")
            if len(self.observation_ids) > 40:
                raise ValueError("A non-summary slide supports at most forty observations")
            if len(self.insight_ids) > 6:
                raise ValueError("A non-summary slide supports at most six insights")
        return self


class PresentationTheme(BaseModel):
    """Model-selected analytical question and its explicit evidence boundary."""

    id: str
    title: str
    question: str
    rationale: str
    chart_ids: list[str] = Field(default_factory=list, max_length=24)
    observation_ids: list[str] = Field(default_factory=list, max_length=180)
    insight_ids: list[str] = Field(default_factory=list, max_length=12)
    caveats: list[str] = Field(default_factory=list, max_length=5)
    source_pages: list[int] = Field(default_factory=list)


class PresentationTopic(BaseModel):
    """A model-selected question, before any presentation chart is chosen."""

    id: str
    title: str
    question: str
    rationale: str
    takeaway: str = ""
    series_ids: list[str] = Field(default_factory=list, max_length=24)
    caveats: list[str] = Field(default_factory=list, max_length=3)


class PresentationOmission(BaseModel):
    """An important considered series omitted from the audience narrative."""

    series_id: str
    reason: str


class PresentationTopicSelection(BaseModel):
    """The semantic topic decision made before chart generation."""

    topics: list[PresentationTopic] = Field(default_factory=list, max_length=8)
    omissions: list[PresentationOmission] = Field(default_factory=list, max_length=12)


class PresentationPlan(BaseModel):
    """AI-selected story plan consumed by the deterministic PPT renderer."""

    title: str
    report_type: str = "Document analysis"
    company: CompanyProfile = Field(default_factory=CompanyProfile)
    planning_origin: Literal["model", "repaired", "topic_compilation", "topic_recovery", "fallback", "legacy", "guided"] = "legacy"
    editorial_status: Literal["unreviewed", "ready", "needs_review", "degraded"] = "unreviewed"
    editorial_notes: list[str] = Field(default_factory=list)
    coverage_notes: list[str] = Field(default_factory=list, max_length=12)
    # Empty remains supported for cached plans created before theme planning.
    themes: list[PresentationTheme] = Field(default_factory=list, max_length=12)
    slides: list[PresentationSlide] = Field(default_factory=list, max_length=96)
