"""Per-layout native writer contract. The model selects all exhibits and sources."""
from typing import Literal, Union

from pydantic import Field, create_model

from adaptive_document_agent.models.decision import (
    Copy, DecisionDraft, EXHIBIT_LIMITS, PassageLink, SparseAdjustment,
)
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed


class SourceMeasure(Closed):
    series: int = Field(ge=1)
    label: Copy
    mark: Literal['bar', 'line']


class SourceReconciliation(Closed):
    reported: int
    adjusted: int
    denominator: int
    reported_rate: int
    adjusted_rate: int
    adjustments: list[int] = Field(max_length=5)
    additional: list[SparseAdjustment] = Field(max_length=5)


class SupportedPoint(Closed):
    heading: Copy
    text: Copy = Field(pattern=r'^(?:[^0-9\[\]]|\[\[[A-Za-z0-9_-]+\]\])+$')
    exhibit: int | None = Field(ge=1)
    context_pages: list[int]
    supporting_series: list[int] = Field(max_length=16)
    passages: list[PassageLink] = Field(max_length=12)


class Narrative(Closed):
    points: list[SupportedPoint] = Field(min_length=1, max_length=4)
    title: Copy
    takeaway: Copy


class PanelPoint(SupportedPoint):
    """Do not let optional punctuation change the sign of a cited amount."""
    # Tight provider-side character limits can force the decoder to stop
    # mid-word. Measure the entire expanded sentence at the slide's actual
    # font size and use the compiler's evidence-preserving fit step.
    heading: Copy = Field(pattern=r'^[^0-9]+$')
    text: Copy = Field(pattern=r'^(?:[^0-9\[\]();；]|\[\[[A-Za-z0-9_-]+\]\])+[.!?。！？]$',
                       description='Write one complete short sentence. Aim for 90–125 characters.')


class PanelNarrative(Closed):
    points: list[PanelPoint] = Field(min_length=1, max_length=4)
    title: Copy = Field(pattern=r'^[^0-9]+$')
    takeaway: Copy = Field(pattern=r'^[^0-9]+$')


def _layout(name, lower, upper):
    # A distinct first key per branch keeps native anyOf alternatives unambiguous.
    fields = {name: (list[SourceMeasure], Field(min_length=lower, max_length=upper)),
              'title': (Copy, ...), 'takeaway': (Copy, ...),
              'implication': (Copy, ...), 'context_pages': (list[int], ...)}
    if name == 'statement':
        fields['reconciliation'] = (SourceReconciliation | None, ...)
    return create_model(name.title().replace('_', '')+'Page', __base__=Closed, **fields)


def draft_schema(remaining, *, panels=None):
    if panels:
        panel = create_model('PlannedPanel', __base__=Closed,
                             panel=(int, Field(ge=1, le=len(panels))), title=(Copy, ...),
                             takeaway=(Copy, ...), implication=(Copy, ...), context_pages=(list[int], ...))
        options = [PanelNarrative, panel]
    else:
        options = [Narrative, *(_layout(name, *bounds) for name, bounds in EXHIBIT_LIMITS.items())]
    page = Union[tuple(options)]
    return create_model('DecisionDraft', __base__=Closed, subject=(Copy, ...),
                        introduction_after=(int, Field(ge=0, le=remaining)),
                        pages=(list[page], Field(min_length=1, max_length=min(18, remaining))),
                        coverage=(list[str], Field(min_length=1)))


def read_draft(response, *, panels=None):
    """Restore ordinary domain keys, preserving every field and its original order."""
    data = response.model_dump()
    remaining = {item['panel']:item for item in (panels or [])}
    for page in data['pages']:
        if 'points' in page:
            page['layout'] = 'narrative'
        elif panels:
            original = remaining.pop(page.pop('panel'), None)
            if not original:
                raise ValueError('Unknown or repeated preflight comparison.')
            page.update(layout=original['layout'], measures=original['measures'])
        else:
            layout, = EXHIBIT_LIMITS.keys() & page.keys()
            page['layout'] = layout
            page['measures'] = page.pop(layout)
    if remaining:
        raise ValueError(f'Missing preflight comparisons: {sorted(remaining)}')
    return DecisionDraft.model_validate(data)


NATIVE_FORMAT = (
    'Each page selects its layout using a single list key. For a narrative return points. '
    'For an exhibit use the layout name (charts, table, chart_table, matrix, statement, balances '
    'or annual_and_balances) as the key holding its ordered measures. No separate layout or measures '
    'keys. A balances or statement page has at most ten rows. Split larger groups by their economic '
    'purpose and compatible dates. Only use annual_and_balances for the two distinct required sections. '
    'Use null for an unused reconciliation, empty lists for unused optional evidence and bar for '
    'irregular dates. Each series ID is one row, including interim counterparts. '
    'Do not mix annual and interim windows on one page. A table, charts or chart_table must '
    'take every series from ONE catalogue window. Plan at least one charts page with two or three '
    'related measures. For statements use the same period basis and currency throughout. '
    'In points keep all digits inside exact source tokens, including dates. Refer to numbered '
    'regulations by their subject when no exact reference is supplied. Keep titles short, avoid '
    'semicolons and give each page one decision-relevant conclusion. '
)
