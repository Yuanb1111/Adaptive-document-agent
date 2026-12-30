"""Edit one addressed comment without asking a model to retype the rest of the slide."""
from copy import deepcopy
import re
from typing import Annotated, Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.outline import POINT_REFERENCE_LIMIT, OutlineCopyEdit, PageDraft, Point, PrintedName
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput

from .reading import tokens


class CommentError(ValueError):
    """Only one numbered comment failed, with no known layout or page-level error."""

    def __init__(self, message, page, index, *, missing=(), grid=None):
        super().__init__(message)
        self.page = page
        self.field = f"point_{index}"
        self.missing = tuple(missing)
        self.grid = grid


def citation_gap(error, clauses):
    """Identify recurrences in this draft. A matching number never establishes its meaning."""
    missing = set(error.missing)
    point = error.page.points[int(error.field[-1]) - 1]
    gap = dict(uncited=sorted(missing), free_slots=POINT_REFERENCE_LIMIT - len(point.references),
               in_label=sorted(tokens(point.label) & missing),
               in_clauses=[sorted(tokens(clause) & missing) for clause in clauses])
    grid = error.grid
    if grid:
        # Keep every signed raw value and the original column order. No inference
        # about the period, sign, or entity is licensed by a repeated digit string.
        gap["visible_exhibit"] = dict(unit=grid["unit"], periods=grid["periods"], note=grid["note"],
                                      series=[dict(label=s["label"], raw=s["raw"]) for s in grid["series"]])
    return gap


POINT_TASK = """
Single-comment edit. Return only the addressed comment's patch, never a pages array.
The exact old text is separated at punctuation in editable_clauses. For each entry in order
give one replacements item: null keeps the exact original, a string replaces that entry
including punctuation, and "" removes it. Keep unaffected clauses with null. Prefer a local
substitution within the disputed clause. Retain its essential context, conditions and effect.
To add information, include it in the replacement for the closest related clause. Concatenating
the results without spaces must give complete Chinese sentences. Check the resulting paragraph
against the line budget. Return label, kind and source_names for the entire resulting comment.
Check every retained and new claim against original. Existing citations are kept unless explicitly
listed in remove_references. Remove an address only if it is wrong or no longer supports any claim
in this comment. Include only newly required passage IDs in add_references. Return [] for no change
to either list. Keep at most eight distinct passages in the final comment. Never trade an existing
figure's source for a new qualification. If necessary remove a secondary claim with its own citation.
If citation_gap is supplied, in_clauses follows editable_clauses in order. Check each flagged
number against original. If it repeats the same measure and period already visible in the exhibit,
prefer keeping the explanation and removing the repeated amount. The exhibit and numeric matches
cannot substitute for citations. For every amount kept add its exact supporting passage. With zero
free_slots also remove one redundant or obsolete citation per addition. Preserve support for every
retained claim. Never resubmit the same unsupported combination of words and references.
If unavailable_names is supplied, each listed spelling is absent from the supplied evidence.
Replace every clause containing one. Do not keep it with null, change only source_names, or
repeat the spelling with different citations. Use an intact, verified alternative from the
original or omit the name while preserving the supported substance and its limits.
"""


def editable_clauses(packet):
    """Return verbatim fragments, never split numeric decimals or infer sentence meaning."""
    fields = packet["editable_fields"]
    if len(fields) != 1 or not re.fullmatch(r"point_[1-3]", fields[0]):
        return None
    index = int(fields[0][-1]) - 1
    if index >= len(packet["previous"]["points"]):
        return None
    original = packet["previous"]["points"][index]["text"]
    return [s for s in re.split(r"(?<=[。！？；])(?=[^”’）】」』])", original) if s]


def point_schema(packet):
    """Constrain the response to the exact paragraph, positions and available citations."""
    field, = packet["editable_fields"]
    prior = tuple(packet["previous"]["points"][int(field[-1]) - 1]["references"])
    count = len(packet["editable_clauses"])
    passages = sorted({k for p in packet["original"] for k, v in p["passages"].items() if len(v.strip()) >= 8})
    if not passages:
        raise ValueError("No substantive source passages in this editing packet")

    def contract(refs):
        return create_model(OutlineCopyEdit.__name__, __base__=StrictStructuredOutput,
            field=(Literal[field], ...),
            replacements=(list[Annotated[str, Field(max_length=320)] | None], Field(min_length=count, max_length=count)),
            label=(str, Point.model_fields["label"]),
            kind=(Point.model_fields["kind"].annotation, ...),
            source_names=(list[PrintedName], Field(max_length=16)),
            add_references=(refs, Field(max_length=POINT_REFERENCE_LIMIT)),
            remove_references=(list[Literal[prior]], Field(max_length=len(prior))))

    if len(passages) + len(prior) < 1000:
        model = contract(list[Literal[tuple(passages)]])
        if not inspect_schema(model.model_json_schema()).needs_compact_choices:
            return model
    return contract(Point.model_fields["references"].annotation)


def assemble_point(packet, patch):
    """Rebuild the proposal locally. It must still pass every page and publication check."""
    if [patch.field] != packet["editable_fields"] or packet["editable_clauses"] != editable_clauses(packet):
        raise ValueError("Patch does not address the supplied comment")
    index = int(patch.field[-1]) - 1
    page = deepcopy(packet["previous"])
    pairs = zip(packet["editable_clauses"], patch.replacements, strict=True)
    text = "".join(old if new is None else new for old, new in pairs)
    prior = page["points"][index]["references"]
    add, remove = patch.add_references, patch.remove_references
    if (len(set(add)) != len(add) or len(set(remove)) != len(remove)
            or not set(remove) <= set(prior) or set(add).intersection(prior)):
        raise ValueError("List each change once. Do not add a previous reference again. "
                         "Remove only addresses from this comment's previous references.")
    refs = [key for key in prior if key not in remove] + add
    page["points"][index] = dict(text=text, label=patch.label, kind=patch.kind,
                                 source_names=patch.source_names, references=refs)
    return PageDraft.model_validate(page)
