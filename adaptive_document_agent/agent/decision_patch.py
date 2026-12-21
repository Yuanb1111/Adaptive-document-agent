"""Small, explicitly selected revisions from other same-source model proposals."""
from typing import Literal

from pydantic import Field

from adaptive_document_agent.models.decision import DecisionDraft, DecisionPage, Exhibit, ReaderCopy


class Revision(ReaderCopy):
    operation: Literal['point','insert','replace','takeaway']
    page: int = Field(ge=1)
    donor: str
    source_page: int = Field(ge=1)
    point: int | None = Field(default=None, ge=1)
    source_point: int | None = Field(default=None, ge=1)
    layout: Literal['charts','table','chart_table'] | None = None


def revise(original, edits, lookup):
    """Indices are one-based in the evolving sequence. Never inherit a verdict or a foreign link."""
    draft = original.model_copy(deep=True)
    for edit in edits:
        donor = lookup(edit.donor)
        origin = donor.pages[edit.source_page-1]
        index = edit.page-1
        if edit.operation=='point':
            target = draft.pages[index]
            if not (isinstance(target,DecisionPage) and isinstance(origin,DecisionPage)
                    and edit.point and edit.source_point and edit.point <= len(target.points)+1):
                raise ValueError('Invalid point revision.')
            point = origin.points[edit.source_point-1].model_copy(deep=True)
            if point.exhibit is not None:
                raise ValueError('Cannot import a foreign exhibit link.')
            target.points[edit.point-1:edit.point] = [point]
        elif edit.operation=='takeaway':
            target = draft.pages[index]
            if not (isinstance(target, Exhibit) and isinstance(origin, Exhibit)
                    and {m.series for m in target.measures} == {m.series for m in origin.measures}):
                raise ValueError('A takeaway revision needs identical underlying series.')
            target.takeaway = origin.takeaway
            target.context_pages = sorted(set(target.context_pages + origin.context_pages))
        else:
            if index > len(draft.pages):
                raise ValueError('Revision is outside the draft.')
            page = origin.model_copy(deep=True)
            if isinstance(page,DecisionPage) and any(p.exhibit for p in page.points):
                raise ValueError('Cannot import a foreign exhibit link.')
            if edit.layout is not None:
                if not isinstance(page,Exhibit):
                    raise ValueError('A new chart layout requires an exhibit.')
                page.layout = edit.layout
            if edit.operation=='replace':
                if not isinstance(page,DecisionPage) or not isinstance(draft.pages[index],DecisionPage):
                    raise ValueError('Cannot replace an exhibit with existing links.')
                draft.pages[index] = page
            else:
                if isinstance(page,Exhibit):
                    before = sum(isinstance(p, Exhibit) for p in draft.pages[:index])
                    for section in draft.narratives:
                        for point in section.points:
                            if point.exhibit and point.exhibit > before:
                                point.exhibit += 1
                if index < draft.introduction_after:
                    draft.introduction_after += 1
                draft.pages.insert(index,page)
    return DecisionDraft.model_validate(draft.model_dump())
