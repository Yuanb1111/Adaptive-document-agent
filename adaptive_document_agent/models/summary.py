"""Complete source-bound introductory reading and model-authored slide decisions."""
from typing import Literal
from pydantic import BaseModel, Field, model_serializer, model_validator
from .summary_display import SummaryDisplay


class SummaryPageRange(BaseModel):
    start_page: int = Field(ge=1)
    end_page: int = Field(ge=1)
    # Internal source-selection audit, not audience-facing slide copy. The
    # gateway output budget bounds generation; never truncate the explanation
    # or reject valid source ranges because it exceeds a display-copy limit.
    reason: str = Field(min_length=1)


class SummarySourceBlock(BaseModel):
    id: str
    page: int
    char_start: int
    char_end: int
    text: str


class SummaryOperand(BaseModel, frozen=True, extra='forbid'):
    """A measurement as declared by the reader. Only Python supplies its coordinates."""

    subject: str = Field(min_length=1)
    value_text: str = Field(min_length=1)
    period_text: str
    role: Literal['reported', 'forecast', 'unspecified']
    source_subject: str = Field(min_length=1)


class SummaryValueLink(SummaryOperand):
    """Historical input. Retain the submitted line separately from the verified location."""
    source_line: int = Field(ge=1)


class SummaryRange(BaseModel, frozen=True, extra='forbid'):
    """Half-open interval in the owned, unmodified part."""
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text: str = Field(min_length=1)


class SummaryWitness(BaseModel, frozen=True, extra='forbid'):
    """Grounded parts of one observation. Table coordinates live on SummaryValue."""
    statement: SummaryRange
    subject: SummaryRange
    qualified_subject: SummaryRange | None = None
    period: SummaryRange | None
    forecast: SummaryRange | None


class SummaryValue(BaseModel, frozen=True):
    """One occurrence in fact.text and its original sentence or resolved table cell."""

    start: int
    end: int
    subject: str
    value_text: str
    period_text: str
    role: Literal['reported', 'forecast', 'unspecified']
    coefficient: str
    currency: str
    unit: str
    basis: str
    periods: tuple[str, ...]
    source_subject: str
    source_value: str
    source_period: str
    source_line: int
    source_quote: str
    # Half-open character offsets in the unmodified SummaryPart.source_text.
    source_start: int
    source_end: int
    table_id: str = ''
    row: int | None = None
    column: int | None = None
    headers: tuple[str, ...] = ()
    witness: SummaryWitness | None = None


class SummaryValueEvidence(BaseModel, frozen=True):
    """The original declared span stays separate from verified support."""

    block_id: str
    page: int
    part_start: int
    quote_start_line: int
    quote_end_line: int
    declared_quote: str
    links: tuple[SummaryValueLink | SummaryOperand, ...]
    values: tuple[SummaryValue, ...] = Field(min_length=1)
    # New readers cite a continuous passage. Keep its submitted spelling and
    # physical location separate, even when the PDF contains wrapped lines.
    evidence: str | None = None
    scope: SummaryRange | None = None


class SummaryFact(BaseModel):
    # Internal reading metadata is retained verbatim; audience labels have
    # their own compact contract below.
    label: str = Field(min_length=1, max_length=6000)
    text: str = Field(min_length=1, max_length=6000)
    source_quote: str = Field(min_length=1, max_length=6000)
    source_pages: list[int] = Field(min_length=1)
    evidence_only: bool = False
    value_evidence: SummaryValueEvidence | None = None

    @model_serializer(mode='wrap')
    def retain_historical_copy(self, serialize):
        data = serialize(self)
        if self.value_evidence is None:
            data.pop('value_evidence', None)
        return data

    @model_validator(mode='after')
    def require_literal_short_evidence(self):
        # A complete isolated source label may be shorter than a publishable
        # citation. It cannot authorize a paraphrase or appear as slide copy.
        if len(self.source_quote.strip()) < 8 and not (
                self.evidence_only and self.source_quote.strip() == self.source_quote
                and self.text == self.source_quote and len(self.source_pages) == 1):
            raise ValueError('Short internal evidence must retain only the literal source passage.')
        return self


SummaryRole = Literal['content', 'heading', 'layout', 'reference']


class SummaryPart(BaseModel):
    id: str
    title: str
    role: SummaryRole
    block_id: str
    start_line: int
    end_line: int
    source_page: int
    source_text: str
    reading_note: str
    facts: list[SummaryFact] = Field(default_factory=list)
    bound_fact_indices: tuple[int, ...] = ()

    @model_serializer(mode='wrap')
    def retain_historical_part(self, serialize):
        data = serialize(self)
        if not self.bound_fact_indices:
            data.pop('bound_fact_indices', None)
        return data


class SummaryFactRef(BaseModel):
    part_id: str
    fact_index: int = Field(ge=0)


class SummarySlideItem(SummaryFact):
    label: str = Field(min_length=1, max_length=60)
    # Transport/storage bound matches authored copy. Readable physical fit is
    # established by the template geometry, never by this character ceiling.
    text: str = Field(min_length=1, max_length=6000)
    source_quote: str = Field(min_length=8, max_length=80000)
    part_ids: list[str] = Field(min_length=1)
    source_refs: list[SummaryFactRef] = Field(default_factory=list)
    continuation_group: str = ''
    continuation_index: int = Field(default=0, ge=0)
    continuation_count: int = Field(default=1, ge=1)
    continuation_digest: str = ''
    reading_fact_copy: bool = False
    display: SummaryDisplay | None = None


class SummarySlidePage(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=65)
    source_section: str = Field(min_length=1, max_length=160)
    items: list[SummarySlideItem] = Field(min_length=1, max_length=4)
    compact: bool = False
    placement: Literal['body', 'appendix'] = 'body'
    # Shared logical-group heading evidence survives whole-item pagination.
    title_source_refs: list[SummaryFactRef] = Field(default_factory=list)


class SummaryPartDecision(BaseModel):
    part_id: str
    decision: Literal['include', 'omit']
    reason: str = Field(min_length=1, max_length=400)


class SummaryReview(BaseModel):
    version: str = 'summary-reading-v2-complete-content'
    document_id: str
    document_sha256: str
    source_pages: list[int]
    scope_ranges: list[SummaryPageRange] = Field(default_factory=list)
    status: Literal['incomplete', 'complete'] = 'incomplete'
    source_blocks: list[SummarySourceBlock] = Field(default_factory=list)
    parts: list[SummaryPart] = Field(default_factory=list)
    decisions: list[SummaryPartDecision] = Field(default_factory=list)
    read_audits: list[dict] = Field(default_factory=list)
    plan_audits: list[dict] = Field(default_factory=list)
    timings_ms: dict[str, int] = Field(default_factory=dict)
    max_intro_slides: int | None = Field(default=None, ge=1, le=5)
    audience_part_ids: list[str] | None = None
    audience_selection: dict = Field(default_factory=dict)
