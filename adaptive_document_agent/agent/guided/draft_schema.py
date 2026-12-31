"""Constrain writing and review responses to the addresses in the current request."""
from typing import Literal

from pydantic import Field, create_model
from pydantic.json_schema import SkipJsonSchema

from adaptive_document_agent.models.executive_brief import BRIEF_EVIDENCE_LIMIT
from adaptive_document_agent.models.outline import (
    POINT_TEXT_LIMIT, CategoryChoice, Finding, OutlineCopyEdit, OutlineCoverageReview,
    OutlineDecisionReview, OutlineSourceReview, PageDraft, Point, PrintedName, RowChoice, Verdict,
)
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput


def native_reporting(gateway):
    supports = getattr(gateway, "supports_strict_schema", None)
    return callable(supports) and supports("report") is True


def proposal_limit(packet):
    """Leave room to finish a revision before enforcing the actual Point limit.

    A decoder forced to stop at the publication boundary can close a broken
    word with punctuation. Excess copy is diagnostic input only. Each path
    must rebuild a standard PageDraft before checking or accepting an edit.
    """
    if packet.get("feedback") and packet.get("previous"):
        return POINT_TEXT_LIMIT + POINT_TEXT_LIMIT // 2
    return POINT_TEXT_LIMIT


def evidence_edit_contract(schema, packet):
    """Preserve normal reasoning for a narrow edit that still reconciles several sources."""
    if schema.__name__ != OutlineCopyEdit.__name__ or not issubclass(schema, StrictStructuredOutput):
        return schema
    fields = set(packet.get("editable_fields", ()))
    previous = packet.get("previous") or {}
    cited = {ref for i, point in enumerate(previous.get("points", ()), 1)
             if {"points", "page", f"point_{i}"} & fields for ref in point["references"]}
    if len(cited) < 3:
        return schema
    # Same strict shape, frozen fields, model, token ceiling and attempt count.
    # A separate operation keeps the gateway's simple-copy policy and cache
    # identity distinct from a correction across a header, row and footnote.
    return create_model("OutlineEvidenceEdit", __base__=schema)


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
    options = tuple(v["id"] for v in packet.get("category_options", ()))

    def contract(*, enumerate_ids):
        refs = list[Literal[tuple(passages)]] if enumerate_ids else Point.model_fields["references"].annotation
        ref_limits = (Field(min_length=1, max_length=BRIEF_EVIDENCE_LIMIT) if section.get("kind") == "synthesis"
                      else Point.model_fields["references"])
        single = section.get("kind") in {"synthesis", "conclusion"}
        point = create_model("CitedPoint", __base__=Point,
                             text=(str, Field(min_length=5, max_length=proposal_limit(packet),
                                              pattern=r"^[^\r\n\\]+$" if single else None)),
                             source_names=(list[PrintedName], Field(max_length=16)),
                             references=(refs, ref_limits))
        row = RowChoice
        if enumerate_ids and choices:
            row = create_model("SelectedRow", __base__=RowChoice, row=(Literal[tuple(choices)], ...))
        figure = (SkipJsonSchema[None], Field(default=None, exclude=True))
        displays = PageDraft.model_fields["display"].annotation if choices else Literal["text"]
        if options:
            has_details = any(opt.get("detail_rows") for opt in packet["category_options"])
            details = ((CategoryChoice.model_fields["detail_labels"].annotation,
                        Field(max_length=4, exclude_if=lambda x: not x)) if has_details else
                       (SkipJsonSchema[list], Field(default_factory=list, exclude=True, max_length=0)))
            selection = create_model("SelectedFigure", __base__=CategoryChoice,
                                     option=(Literal[options], ...), detail_labels=details)
            figure = (selection | None, Field(..., exclude_if=lambda x: x is None))
            if not choices:
                displays = Literal["chart", "text"]
        page = create_model("QuestionPage", __base__=PageDraft,
                            key=(Literal[section["key"]], ...),
                            points=(list[point], PageDraft.model_fields["points"]),
                            rows=(list[row], PageDraft.model_fields["rows"] if choices else Field(max_length=0)),
                            figure=figure, display=(displays, ...))
        return create_model(operation.__name__, __base__=StrictStructuredOutput,
                            pages=(list[page], Field(min_length=1, max_length=1)))

    # A large document can exceed the native enum limits. Keep the single-page
    # contract and check every address locally instead of dropping any sources.
    if len(choices) + len(passages) <= 1000:
        scoped = contract(enumerate_ids=True)
        if not inspect_schema(scoped.model_json_schema()).needs_compact_choices:
            return scoped
    return contract(enumerate_ids=False)
