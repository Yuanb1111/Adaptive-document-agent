"""Constrain writing and review responses to the addresses in the current request."""
from typing import Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.executive_brief import BRIEF_EVIDENCE_LIMIT
from adaptive_document_agent.models.outline import (
    Finding, OutlineCoverageReview, OutlineDecisionReview, OutlineSourceReview, PageDraft, Point, PrintedName,
    RowChoice, Verdict,
)
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput


def native_reporting(gateway):
    supports = getattr(gateway, "supports_strict_schema", None)
    return callable(supports) and supports("report") is True


def verdict_schema(gateway, operation, keys):
    """Limit the number and addresses of verdicts. Always check uniqueness locally too."""
    if not native_reporting(gateway):
        return operation
    keys = tuple(keys)
    vote = operation in (OutlineSourceReview, OutlineCoverageReview, OutlineDecisionReview)
    verdict = create_model("QuestionVerdict", __base__=Verdict,
                           key=(Literal[keys], ...),
                           finding=(Finding if vote else Finding | None, ...),
                           checked_names=(list[PrintedName], Field(max_length=48 if operation is OutlineSourceReview else 0)),
                           additional_pages=(list[int], Field(max_length=4)),
                           edit_fields=(Verdict.model_fields["edit_fields"].annotation, Field(max_length=8)))
    return create_model(operation.__name__, __base__=StrictStructuredOutput,
                        verdicts=(list[verdict], Field(min_length=len(keys), max_length=len(keys))))


def draft_schema(gateway, operation, packet):
    """Use native constraints when supported. The same page checks run on every route."""
    if not native_reporting(gateway):
        return operation
    passages = sorted({key for page in packet["original"] for key, text in page["passages"].items()
                       if len(text.strip()) >= 8})
    choices = sorted({row[0] for grid in packet["grids"] for field in ("choices", "table_only")
                      for row in grid.get(field, ())})
    if not passages:
        raise ValueError("No substantive source passages in this writing packet")
    section = packet["section"]

    def contract(*, enumerate_ids):
        refs = list[Literal[tuple(passages)]] if enumerate_ids else Point.model_fields["references"].annotation
        ref_limits = (Field(min_length=1, max_length=BRIEF_EVIDENCE_LIMIT) if section.get("kind") == "synthesis"
                      else Point.model_fields["references"])
        point = create_model("CitedPoint", __base__=Point,
                             source_names=(list[PrintedName], Field(max_length=16)),
                             references=(refs, ref_limits))
        row = RowChoice
        if enumerate_ids and choices:
            row = create_model("SelectedRow", __base__=RowChoice, row=(Literal[tuple(choices)], ...))
        page = create_model("QuestionPage", __base__=PageDraft,
                            key=(Literal[section["key"]], ...),
                            points=(list[point], PageDraft.model_fields["points"]),
                            rows=(list[row], PageDraft.model_fields["rows"] if choices else Field(max_length=0)),
                            display=(PageDraft.model_fields["display"].annotation if choices else Literal["text"], ...))
        return create_model(operation.__name__, __base__=StrictStructuredOutput,
                            pages=(list[page], Field(min_length=1, max_length=1)))

    # A large document can exceed the native enum limits. Keep the single-page
    # contract and check every address locally instead of dropping any sources.
    if len(choices) + len(passages) <= 1000:
        scoped = contract(enumerate_ids=True)
        if not inspect_schema(scoped.model_json_schema()).needs_compact_choices:
            return scoped
    return contract(enumerate_ids=False)
