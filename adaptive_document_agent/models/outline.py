"""A user-selected research outline and its page-addressable evidence contracts."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator


def _passage_key(value):
    """Only an isolated trailing role label may accompany one exact address."""
    if isinstance(value, str):
        match = re.fullmatch(r"(P[1-9][0-9]*\.[1-9][0-9]*)\s*[(（]([^\W\d_]+(?: [^\W\d_]+){0,3})[)）]",
                             value.strip())
        if match and len(match[2]) <= 32:
            return match[1]
    return value


PassageKey = Annotated[
    str, Field(pattern=r"^P[1-9][0-9]*\.[1-9][0-9]*$"), BeforeValidator(_passage_key)
]
PrintedName = Annotated[str, Field(min_length=1, max_length=120)]
POINT_REFERENCE_LIMIT = 8


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class Section(Record):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    title: str = Field(min_length=1, max_length=22)
    kind: Literal["cover", "introduction", "synthesis", "evidence", "risks", "conclusion", "sources"]
    question: str = Field(min_length=1, max_length=420)
    primary: str = Field(min_length=1, max_length=160)
    check: str = Field(min_length=1, max_length=160)
    visual: Literal["text", "table", "chart", "auto"] = "text"
    category_goal: Literal["ranking", "breakdown"] | None = Field(default=None, exclude_if=lambda x: x is None)


class ReportOutline(Record):
    name: str = Field(min_length=1, max_length=32)
    audience: str = Field(min_length=1, max_length=600)
    language: Literal["chinese"]
    sections: list[Section] = Field(min_length=6, max_length=20)

    @model_validator(mode="after")
    def structure(self):
        keys = {s.key for s in self.sections}
        kinds = [s.kind for s in self.sections]
        if len(keys) != len(kinds):
            raise ValueError("Each research question needs a unique address")
        body = kinds[3:-2]
        if body[-1:] == ["risks"]:
            body = body[:-1]
        if (kinds[:3] != ["cover", "introduction", "synthesis"]
                or kinds[-2:] != ["conclusion", "sources"] or not 1 <= len(body) <= 10
                or set(body) != {"evidence"}):
            raise ValueError("Expected an opening, one to ten evidence topics, optional risks, conclusion and sources")
        if any(s.kind != "evidence" and s.visual != "text" for s in self.sections):
            raise ValueError("Only evidence topics can request structured exhibits")
        if any(s.category_goal and s.visual not in {"auto", "chart"} for s in self.sections):
            raise ValueError("Only chart-capable evidence topics accept category comparisons")
        return self

    @property
    def research(self):
        return [s for s in self.sections if s.kind in {"introduction", "evidence", "risks"}]

    @property
    def synthesis(self):
        return [s for s in self.sections if s.kind in {"synthesis", "conclusion"}]


class Lead(Record):
    key: str
    pages: list[int] = Field(min_length=1, max_length=5)
    relevance: str = Field(min_length=1, max_length=250)


class OutlineScan(Record):
    leads: list[Lead] = Field(max_length=20)


class Route(Record):
    key: str
    primary: list[int] = Field(min_length=1, max_length=6)
    checks: list[int] = Field(max_length=4)
    rationale: str = Field(min_length=1, max_length=350)
    # Decided once by the planner. These questions guide coverage, never establish facts.
    priorities: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=3)


class OutlineRoutes(Record):
    routes: list[Route]


class Identity(Record):
    subject: str = Field(min_length=1, max_length=110)
    dated: str = Field(max_length=52)
    references: list[PassageKey] = Field(min_length=1, max_length=4)


class OutlineCover(Record):
    identity: Identity


POINT_TEXT_LIMIT = 320


class Point(Record):
    label: str = Field(min_length=1, max_length=16)
    # The wire bound allows mixed-script names, dates and currency. The final
    # 16pt line budget applies to the entire set of comments before any vote.
    text: str = Field(min_length=5, max_length=POINT_TEXT_LIMIT)
    kind: Literal["fact", "interpretation", "condition", "limitation"]
    references: list[PassageKey] = Field(min_length=1, max_length=POINT_REFERENCE_LIMIT)
    source_names: list[PrintedName] = Field(default_factory=list, max_length=16)


class RowChoice(Record):
    row: str
    label: str = Field(min_length=1, max_length=15)


class CategoryChoice(Record):
    """Only a source identifier and editorial labels. No model-supplied amounts or shares."""
    option: str = Field(pattern=r"^F[a-f0-9]{12}$")
    title: str = Field(min_length=2, max_length=18)
    labels: list[Annotated[str, Field(min_length=1, max_length=16)]] = Field(min_length=2, max_length=8)
    detail_labels: list[Annotated[str, Field(min_length=1, max_length=12)]] = Field(
        default_factory=list, max_length=4, exclude_if=lambda x: not x)


class PageDraft(Record):
    key: str
    headline: str = Field(min_length=4, max_length=42)
    points: list[Point] = Field(min_length=2, max_length=3)
    rows: list[RowChoice] = Field(max_length=5)
    display: Literal["text", "chart", "table"]
    figure: CategoryChoice | None = Field(default=None, exclude_if=lambda x: x is None)
    # Audit-only. A downgraded or unavailable exhibit must be justified.
    evidence_note: str = Field(min_length=1, max_length=320)


class OutlineCopy(Record):
    pages: list[PageDraft] = Field(min_length=1, max_length=16)


class OutlineCopyEdit(OutlineCopy):
    """A field-specific edit with a frozen exhibit and at least one locked comment."""
    pages: list[PageDraft] = Field(min_length=1, max_length=1)


class OutlineSynthesis(Record):
    """A separate, gateway-routed author for the decision summary."""
    pages: list[PageDraft] = Field(min_length=1, max_length=1)


class OutlineConclusion(OutlineSynthesis):
    """A separate usage receipt for the closing recommendation."""


Finding = Literal["verified", "advisory", "evidence_error", "unanswered_requirement",
                  "misleading_omission", "inconsistent_decision", "unreadable"]


class Verdict(Record):
    key: str
    # Old transcripts and non-native checks can have only the original signed vote.
    finding: Finding | None = None
    reason: str = Field(min_length=1, max_length=650)
    accepted: bool
    # These are addresses, never evidence supplied by a reviewer.
    additional_pages: list[int] = Field(default_factory=list, max_length=4)
    checked_names: list[PrintedName] = Field(default_factory=list, max_length=48)
    # The union of independently identified fields bounds the next draft.
    edit_fields: list[Literal["headline", "point_1", "point_2", "point_3", "points",
                              "labels", "exhibit", "page"]] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def consistent_vote(self):
        if self.finding is None:
            return self
        if self.accepted != (self.finding in {"verified", "advisory"}):
            raise ValueError("Finding and vote conflict. Any factual, evidence or material issue requires rejection.")
        if self.accepted and (self.edit_fields or self.additional_pages):
            raise ValueError("An accepted finding cannot request edits or further source review.")
        return self


class OutlineCoverageReview(Record):
    verdicts: list[Verdict]


class OutlineDraftCheck(Record):
    """The research author's editorial pass cannot stand in for any independent verdict."""
    verdicts: list[Verdict]


class OutlineRevisionCheck(Record):
    """Check the author's corrections against the previous copy, objections and source."""
    verdicts: list[Verdict]


class DraftRecord(Record):
    pages: list[PageDraft]
    verdicts: list[Verdict]


class OutlineSourceReview(Record):
    verdicts: list[Verdict]


class OutlineDecisionReview(Record):
    verdicts: list[Verdict]


class ReviewRecord(Record):
    role: Literal["coverage", "source", "decision"]
    digest: str
    verdicts: list[Verdict]
    examined_pages: list[int]


class GuidedReport(Record):
    """Input, intermediate rejections and exact approved copy travel together."""
    outline: ReportOutline
    scope: list[int]
    scanned: list[int] = Field(default_factory=list)
    leads: list[Lead] = Field(default_factory=list)
    routes: list[Route] = Field(default_factory=list)
    identity: Identity | None = None
    pages: list[PageDraft] = Field(default_factory=list)
    draft_check: DraftRecord | None = None
    draft_revision: DraftRecord | None = None
    reviews: list[ReviewRecord] = Field(default_factory=list)
    history: list[dict] = Field(default_factory=list)
    approval: str = ""
