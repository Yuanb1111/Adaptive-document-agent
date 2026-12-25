"""Data exchanged for an evidence-bound executive presentation."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator


class ReaderCopy(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)


# This is a transport safeguard, not a layout limit. Presentation capacity
# depends on the exact text, native font, available width and neighbouring copy.
Copy = Annotated[str, Field(min_length=1, max_length=2000)]


class DecisionPriority(ReaderCopy):
    question: Copy = Field(description='One material issue the reader must see and why it could change the decision.')
    pages: list[int] = Field(min_length=1, max_length=5, description='Physical PDF pages most likely to support the issue.')
    quote_values: bool = Field(description='Require source numbers in a narrative point for material non-chart disclosures.')


class DecisionFocus(ReaderCopy):
    relevant: bool = Field(description='Is there enough meaningful comparable evidence for a decision deck?')
    priorities: list[DecisionPriority] = Field(max_length=8, description='Material issues in descending order of importance.')
    open_questions: list[Copy] = Field(description='Material uncertainties that require explicit qualification.')

    @property
    def pages(self):
        return sorted({p for item in self.priorities for p in item.pages})

    @model_validator(mode='after')
    def validate_scope(self):
        if self.relevant and not self.priorities:
            raise ValueError('A relevant decision needs at least one material priority.')
        if len(self.pages) > 18 or any(n < 1 for n in self.pages):
            raise ValueError('Select at most eighteen distinct physical PDF pages.')
        return self


class Disclosure(ReaderCopy):
    """Quantitative disclosure. Only validated series or literal numerical IDs count."""
    topic: Copy
    series: list[Annotated[int, Field(ge=1)]] = Field(max_length=12)
    references: list[Annotated[str, Field(pattern=r'^[A-Za-z0-9_-]+$')]] = Field(max_length=20)

    @model_validator(mode='after')
    def concrete(self):
        if not self.series and not self.references:
            raise ValueError('A disclosure needs a specific series or source reference.')
        if any(len(ids)!=len(set(ids)) for ids in (self.series,self.references)):
            raise ValueError('A disclosure repeats an evidence identifier.')
        return self


class QualitativeDisclosure(ReaderCopy):
    """A non-numeric claim or limitation. The writer must identify supporting paragraphs."""
    kind: Literal['qualitative']
    topic: Copy
    source_pages: list[Annotated[int,Field(ge=1)]] = Field(min_length=1,max_length=5)

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.source_pages))!=len(self.source_pages):
            raise ValueError('Repeated qualitative source page.')
        return self


class DisclosureFocus(DecisionFocus):
    """Current wire format. Historic DecisionFocus objects retain their original digest."""
    disclosures: list[Disclosure] = Field(max_length=32)

    @model_validator(mode='after')
    def distinct(self):
        if self.relevant and not self.disclosures:
            raise ValueError('Select the indispensable evidence before writing.')
        if len({d.topic.casefold() for d in self.disclosures})!=len(self.disclosures):
            raise ValueError('Duplicate disclosure topic.')
        return self


class DecisionTopic(ReaderCopy):
    topic: Copy
    level: Literal['P0','P1','P2']
    disclosures: list[Annotated[int,Field(ge=1)]] = Field(description='One-based required disclosure numbers.')
    source_pages: list[Annotated[int,Field(ge=1)]] = Field(description='Sources of qualitative evidence or limitations.')
    rationale: Copy


class DecisionAgenda(DisclosureFocus):
    disclosures: list[Disclosure | QualitativeDisclosure] = Field(max_length=32)
    topics: list[DecisionTopic] = Field(max_length=32)

    @model_validator(mode='after')
    def scope(self):
        if not self.relevant:
            return self
        if not any(t.level=='P0' for t in self.topics):
            raise ValueError('Identify the essential topics before writing.')
        if len({t.topic.casefold() for t in self.topics})!=len(self.topics):
            raise ValueError('Duplicate materiality topic.')
        for topic in self.topics:
            if topic.level=='P0' and not (topic.disclosures or topic.source_pages):
                raise ValueError('An essential topic requires visible evidence or a sourced limitation.')
        linked = {i for t in self.topics for i in t.disclosures}
        if linked!=set(range(1,len(self.disclosures)+1)):
            raise ValueError('Map all and only the selected disclosures to materiality topics.')
        for i,target in enumerate(self.disclosures,1):
            if isinstance(target,QualitativeDisclosure):
                owners = [t for t in self.topics if i in t.disclosures]
                if not all(set(target.source_pages)<=set(t.source_pages) for t in owners):
                    raise ValueError('Qualitative evidence falls outside the linked topic.')
        return self


def read_focus(payload):
    if 'topics' in payload:
        return DecisionAgenda.model_validate(payload)
    cls = DisclosureFocus if 'disclosures' in payload else DecisionFocus
    return cls.model_validate(payload)


class Measure(ReaderCopy):
    series: int
    label: Copy
    mark: Literal['bar', 'line'] = 'bar'


class Headline(ReaderCopy):
    title: Copy
    takeaway: Copy


class SparseAdjustment(ReaderCopy):
    observation: Copy = Field(description='A supplied single observed amount with printed dashes in the other periods.')
    label: Copy


class Reconciliation(ReaderCopy):
    """Series IDs only. The compiler checks signed sums and both published percentages."""
    reported: int
    adjusted: int
    denominator: int
    reported_rate: int
    adjusted_rate: int
    adjustments: list[int] = Field(max_length=5)
    additional: list[SparseAdjustment] = Field(default_factory=list,max_length=5)


EXHIBIT_LIMITS = {
    'charts': (1, 3), 'table': (2, 6), 'chart_table': (2, 4), 'matrix': (4, 9),
    'statement': (2, 10), 'balances': (2, 10), 'annual_and_balances': (3, 16),
    'paired_table': (7, 12),
}


class Exhibit(Headline):
    layout: Literal['charts', 'table', 'chart_table', 'matrix', 'statement', 'balances',
                    'annual_and_balances', 'paired_table']
    measures: list[Measure] = Field(min_length=1, max_length=16)
    implication: Copy
    context_pages: list[int] = Field(default_factory=list)
    reconciliation: Reconciliation | None = None

    @model_serializer(mode='wrap')
    def wire(self, handler):
        payload = handler(self)
        if self.reconciliation is None:
            payload.pop('reconciliation',None)
        return payload

    @model_validator(mode='after')
    def validate_layout(self):
        lower, upper = EXHIBIT_LIMITS[self.layout]
        if not lower <= len(self.measures) <= upper:
            raise ValueError(f'{self.layout} needs {lower} to {upper} measures.')
        if self.reconciliation is not None and (
                self.layout!='statement' or len(self.measures)+len(self.reconciliation.additional)>10):
            raise ValueError('Reconciliations require a statement with at most ten visible rows.')
        return self

    @property
    def chart_measures(self):
        if self.layout == 'charts':
            return self.measures
        return self.measures[:1] if self.layout == 'chart_table' else []


class PassageLink(ReaderCopy):
    disclosure: int = Field(ge=1,description='One-based position in preflight.disclosures.')
    passage: str = Field(pattern=r'^p[1-9][0-9]*[bt][0-9]+$',description='Exact supplied source paragraph ID.')


class DecisionPoint(ReaderCopy):
    heading: Copy
    text: Copy
    exhibit: int | None = Field(default=None, ge=1, description='One-based exhibit index, skipping narrative pages.')
    context_pages: list[int] = Field(default_factory=list)
    supporting_series: list[Annotated[int,Field(ge=1)]] = Field(default_factory=list, max_length=16)
    passages: list[PassageLink] = Field(default_factory=list,max_length=12)

    @model_serializer(mode='wrap')
    def wire(self, handler):
        # Keep archived zero-link drafts byte-for-byte compatible with their review digests.
        payload = handler(self)
        if not self.supporting_series:
            payload.pop('supporting_series',None)
        if not self.passages:
            payload.pop('passages',None)
        return payload


class DecisionPage(Headline):
    layout: Literal['narrative']
    points: list[DecisionPoint] = Field(min_length=1, max_length=4)


Page = Annotated[Exhibit | DecisionPage, Field(discriminator='layout')]


class DecisionDraft(ReaderCopy):
    subject: Copy
    introduction_after: int = Field(ge=0, description='Insert reviewed overview after this many authored pages.')
    pages: list[Page] = Field(min_length=1, max_length=18, description='Ordered reader pages, excluding cover, reviewed overview and closing.')
    coverage: list[str] = Field(min_length=1, description='Coverage and justified omissions by material topic.')

    @property
    def exhibits(self):
        return [page for page in self.pages if isinstance(page, Exhibit)]

    @property
    def narratives(self):
        return [page for page in self.pages if isinstance(page, DecisionPage)]


class CopyEdit(ReaderCopy):
    field: str
    text: Copy


class FittedCopy(ReaderCopy):
    edits: list[CopyEdit]


class DecisionReview(BaseModel):
    accepted: bool
    language_correct: bool
    evidence_supported: bool
    coverage_complete: bool
    supported_exhibits: list[int] = Field(description='One-based indices independently verified, skipping narrative pages.')
    assessment: str = Field(min_length=10, description='Justify the decision and identify any defects.')


class ReviewFinding(ReaderCopy):
    severity: Literal['critical','major','minor','suggestion']
    category: Literal['accuracy','evidence','material_omission','analysis','language','readability']
    authored_pages: list[Annotated[int,Field(ge=1)]]
    physical_sources: list[Annotated[int,Field(ge=1)]]
    problem: Copy
    decision_effect: Copy
    correction: Copy


class ReviewCheck(ReaderCopy):
    id: str = Field(pattern=r'^[DR][1-9][0-9]*$')
    verified: bool
    basis: Copy = Field(description='Visible evidence or unresolved problem, with location.')


class SemanticReview(DecisionReview):
    model_config = ConfigDict(extra='forbid')
    findings: list[ReviewFinding]
    checks: list[ReviewCheck] = Field(default_factory=list)

    @model_serializer(mode='wrap')
    def wire(self, handler):
        payload = handler(self)
        if not self.checks:
            # Preserve the original digest of reviews predating itemized checks.
            payload.pop('checks', None)
        return payload


def read_review(payload):
    model = SemanticReview if 'findings' in payload else DecisionReview
    return model.model_validate(payload)
