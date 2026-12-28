"""Source-bound editorial summary shared by the Overview tab and PowerPoint."""
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

BRIEF_EVIDENCE_LIMIT = 6
# Chart-linked findings may also need original passages for the plotted
# values and their definitions. These are citations, never extra claims.
LINKED_EVIDENCE_LIMIT = BRIEF_EVIDENCE_LIMIT + 2
BRIEF_LABEL_LIMIT = 60
BRIEF_TABLE_CELL_LIMIT = 180


class BriefQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page: int = Field(ge=1)
    text: str = Field(min_length=8, max_length=1800)


class BriefQuantityRepresentation(BaseModel):
    """Model-declared magnitude wording bound to one signed quoted quantity."""
    model_config = ConfigDict(extra="forbid")
    quantity_text: str = Field(min_length=1, max_length=100)
    source_value: str = Field(min_length=1, max_length=60)
    representation: Literal["absolute_magnitude"]


class BriefComparisonTable(BaseModel):
    """Model-selected source comparisons, with no executable expressions."""
    model_config = ConfigDict(extra="forbid")
    headers: list[str] = Field(min_length=2, max_length=4)
    rows: list[list[str]] = Field(min_length=1, max_length=8)

    @model_validator(mode='after')
    def rectangular(self):
        if any(len(row) != len(self.headers) for row in self.rows):
            raise ValueError('Brief comparison tables must be rectangular.')
        if any(not cell.strip() or len(cell) > BRIEF_TABLE_CELL_LIMIT for row in [self.headers, *self.rows] for cell in row):
            raise ValueError('Brief table cells must be nonempty and at most 180 characters.')
        return self


class ExecutiveBriefItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    unlinked_evidence_limit: ClassVar[int] = BRIEF_EVIDENCE_LIMIT
    label: str = Field(min_length=1, max_length=BRIEF_LABEL_LIMIT)
    text: str = Field(min_length=1, max_length=550)
    source_detail: SkipJsonSchema[str] = Field(default='', max_length=550, exclude_if=lambda text: not text)
    # Validate links first so evidence errors are reported even when the copy
    # is also overlong. Only pure copy errors qualify for a model correction.
    analysis_slide_ids: list[str] = Field(default_factory=list, max_length=2, exclude_if=lambda ids: not ids)
    evidence: list[BriefQuote] = Field(min_length=1, max_length=LINKED_EVIDENCE_LIMIT)
    quantity_representations: list[BriefQuantityRepresentation] = Field(default_factory=list, max_length=20)
    comparison_table: BriefComparisonTable | None = None

    @field_validator("evidence")
    @classmethod
    def evidence_limit(cls, evidence: list[BriefQuote], info: ValidationInfo) -> list[BriefQuote]:
        if len(evidence) > cls.unlinked_evidence_limit and not any(
                slide.strip() for slide in info.data.get("analysis_slide_ids", ())):
            raise ValueError("Extra source passages require a linked analysis exhibit.")
        return evidence

    @property
    def display_text(self) -> str:
        return '\n'.join(filter(None, (self.text, self.source_detail)))


def brief_claim_text(item: ExecutiveBriefItem, *, include_label: bool = True,
                     canonicalize_table_signs: bool = False) -> str:
    table = item.comparison_table
    cells = [cell for row in [table.headers, *table.rows] for cell in row] if table else []
    if canonicalize_table_signs:
        import re
        # A complete literal accounting cell has an explicit negative sign.
        # This validation view never rewrites source/display cells or prose.
        cells = ['-' + cell.strip()[1:-1].strip()
                 if re.fullmatch(r'\s*\(\s*\d[\d,. ]*\s*\)\s*', cell) else cell for cell in cells]
    return '. '.join([*([item.label] if include_label else []), item.display_text, *cells])


class ExecutiveBrief(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="Key takeaways", min_length=1, max_length=100)
    items: list[ExecutiveBriefItem] = Field(min_length=1, max_length=7)
