"""Edit one addressed comment without asking a model to retype the rest of the slide."""
from copy import deepcopy
import re
from typing import Annotated, Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.outline import (
    POINT_REFERENCE_LIMIT, POINT_TEXT_LIMIT, OutlineCopyEdit, PageDraft, Point, PrintedName,
)
from adaptive_document_agent.services.llm.native_schema import inspect_schema
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput

from .draft_schema import proposal_limit
from .reading import tokens


class PatchCapacityError(ValueError):
    """No valid PageDraft yet. Retain the whole proposed comment for a bounded rewrite."""

    def __init__(self, message, field, previous, rejected, *, page=None):
        super().__init__(message)
        self.field = field
        self.previous = previous
        self.rejected = rejected
        self.page = page


class CommentError(ValueError):
    """One numbered comment failed its evidence checks, possibly alongside an overflow."""

    def __init__(self, message, page, index, *, missing=(), grid=None, overflow=False):
        super().__init__(message)
        self.page = page
        self.field = f"point_{index}"
        self.missing = tuple(missing)
        self.grid = grid
        self.overflow = overflow


def citation_gap(error, clauses, grids=()):
    """Identify recurrences in this draft. A matching number never establishes its meaning."""
    missing = set(error.missing)
    point = error.page.points[int(error.field[-1]) - 1]
    gap = dict(uncited=sorted(missing), free_slots=POINT_REFERENCE_LIMIT - len(point.references),
               in_label=sorted(tokens(point.label) & missing),
               in_clauses=[sorted(tokens(clause) & missing) for clause in clauses])
    grid = error.grid
    if grid and "figure" in grid:
        gap["visible_exhibit"] = grid["figure"]
        return gap
    if grid:
        # Keep every signed raw value and the original column order. No inference
        # about the period, sign, or entity is licensed by a repeated digit string.
        gap["visible_exhibit"] = dict(unit=grid["unit"], periods=grid["periods"], note=grid["note"],
                                      series=[dict(label=s["label"], raw=s["raw"]) for s in grid["series"]])
        selected = {row.row for row in error.page.rows} if grids else set()
        anchors = {}
        for group in grids:
            for key, refs in group.get("row_references", {}).items():
                if key in selected:
                    anchors[key] = dict(header=group.get("header_references", []), cells=refs)
        if anchors:
            gap["exhibit_passages"] = anchors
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
If a correction combines two clauses, replace one with the complete supported wording and
return "" for the redundant clause. A null would repeat it. Count the unchanged words too.
The ENTIRE assembled text, including all unchanged clauses and punctuation, must fit in
320 characters. Write substantially less for a narrow frame. Replace redundant wording
when adding a qualification. Read every complete sentence after joining the clauses.
Check every retained and new claim against original. Existing citations are kept unless explicitly
listed in remove_references. Remove an address only if it is wrong or no longer supports any claim
in this comment. Include only newly required passage IDs in add_references. Return [] for no change
to either list. Keep at most eight distinct passages in the final comment. Never trade an existing
figure's source for a new qualification. If necessary remove a secondary claim with its own citation.
If citation_gap is supplied, in_clauses follows editable_clauses in order. Check each flagged
number against original. If it repeats the same measure and period already visible in the exhibit,
prefer keeping the explanation and removing the repeated amount. The exhibit and numeric matches
cannot substitute for citations. Use exhibit_passages to locate each selected row and its header.
For every amount kept add its exact supporting passage. With zero
free_slots also remove one redundant or obsolete citation per addition. Preserve support for every
retained claim. Never resubmit the same unsupported combination of words and references.
On retry, rejected_comment shows how your last patch read after assembly. Its citation_gap, if
present, refers to the resulting clauses in the original slot order. Use the latest fit_targets
when supplied. Return the entire corrected patch relative to the ORIGINAL editable_clauses and
the ORIGINAL references. A null replacement restores the original clause, not your last edit.
If unavailable_names is supplied, each listed spelling is absent from the supplied evidence.
Replace every clause containing one. Do not keep it with null, change only source_names, or
repeat the spelling with different citations. Use an intact, verified alternative from the
original or omit the name while preserving the supported substance and its limits.
"""

PARAGRAPH_TASK = """
Rewrite ONE complete Chinese comment in the requested field, including the supporting paragraph
after the newline if applicable. Its text and citations are
bounded as a whole. If supplied, rejected_comment was not validated. Its rejected_clauses
correspond to citation_gap.in_clauses in order. Never use an incomplete number or a clipped
phrase as evidence. Re-read its full original, including the unit and sign.
Address all outstanding objections from feedback while keeping
the essential qualifications in previous. Do not repeat text or a number already shown
in the exhibit. Name the subject once, group related facts, and retain exact conditions.
Keep all dates and exceptions needed to interpret the claims. Check which parts of the
answer the other paragraphs already cover. When fit_targets is present aim just below
aim_characters. It accounts for the space left by the other paragraphs and the visual.
Plan a natural ending well before 320 characters and use at most eight citations. Use concise declarative sentences
ending in 。 and never force punctuation onto an incomplete phrase. Check previous_layout.
Return the entire text, label, kind, visible source_names and all required references for
this comment only. Each retained number needs its own support. Do not output patches.
"""


def needs_whole_comment(point):
    """At a hard limit, a list of separately bounded deltas cannot constrain the result."""
    return ("\n" in point["text"] or len(point["text"]) >= POINT_TEXT_LIMIT
            or len(point["references"]) >= POINT_REFERENCE_LIMIT)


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

    additions = [key for key in passages if key not in prior]

    def contract(refs):
        return create_model(OutlineCopyEdit.__name__, __base__=StrictStructuredOutput,
            field=(Literal[field], ...),
            replacements=(list[Annotated[str, Field(max_length=proposal_limit(packet))] | None],
                          Field(min_length=count, max_length=count)),
            label=(str, Point.model_fields["label"]),
            kind=(Point.model_fields["kind"].annotation, ...),
            source_names=(list[PrintedName], Field(max_length=16)),
            add_references=(refs, Field(max_length=min(POINT_REFERENCE_LIMIT, len(additions)))),
            remove_references=(list[Literal[prior]], Field(max_length=len(prior))))

    if additions and len(additions) + len(prior) <= 1000:
        model = contract(list[Literal[tuple(additions)]])
        if not inspect_schema(model.model_json_schema()).needs_compact_choices:
            return model
    return contract(Point.model_fields["references"].annotation)


def paragraph_schema(packet):
    """Bound the assembled output itself when a list of deltas could not express its limit."""
    field, = packet["editable_fields"]
    passages = sorted({k for p in packet["original"] for k, v in p["passages"].items() if len(v.strip()) >= 8})
    if not passages:
        raise ValueError("No substantive source passages in this editing packet")

    def contract(refs):
        return create_model(OutlineCopyEdit.__name__, __base__=StrictStructuredOutput,
            field=(Literal[field], ...), label=(str, Point.model_fields["label"]),
            text=(str, Field(min_length=5, max_length=proposal_limit(packet),
                             pattern=r"^[^\r\n]+。[）)】]?[”’」』]?(\n[^\r\n]+。[）)】]?[”’」』]?)?$")),
            kind=(Point.model_fields["kind"].annotation, ...),
            source_names=(list[PrintedName], Field(max_length=16)),
            references=(refs, Field(min_length=1, max_length=min(POINT_REFERENCE_LIMIT, len(passages)))))

    if len(passages) <= 1000:
        model = contract(list[Literal[tuple(passages)]])
        if not inspect_schema(model.model_json_schema()).needs_compact_choices:
            return model
    return contract(Point.model_fields["references"].annotation)


def assemble_paragraph(packet, reply):
    if packet["editable_fields"] != [reply.field]:
        raise ValueError("Rewrite only the requested paragraph")
    page = deepcopy(packet["previous"])
    if len(reply.text) > POINT_TEXT_LIMIT:
        raise ValueError(f"{reply.field}: {len(reply.text)} characters exceeds {POINT_TEXT_LIMIT}. "
                         "Rewrite the full paragraph more concisely, preserving the last complete claim.")
    page["points"][int(reply.field[-1]) - 1] = reply.model_dump(exclude={"field"})
    return PageDraft.model_validate(page)


def bounded_proposal(page, previous):
    """Check the locked result, retaining all other edits when one paragraph needs rewriting."""
    proposal = page.model_dump()
    long = [i for i, point in enumerate(page.points) if len(point.text) > POINT_TEXT_LIMIT]
    if long:
        sizes = ", ".join(f"point_{i+1} has {len(page.points[i].text)}" for i in long)
        reason = (f"{sizes} characters. Limit {POINT_TEXT_LIMIT} per comment. Condense the wording "
                  "without cutting a sentence or losing any material condition, figure or source.")
        if len(long) == 1 and previous and len(previous["points"]) == len(page.points):
            i, = long
            rejected = proposal["points"][i]
            proposal["points"][i] = previous["points"][i]
            raise PatchCapacityError(reason, f"point_{i+1}", PageDraft.model_validate(proposal).model_dump(),
                                     rejected, page=page)
        raise ValueError(reason)
    return PageDraft.model_validate(proposal)


def patch_feedback(packet, patch, error):
    """Return the actual rejected comment without changing the base of the next patch."""
    from .fit_edit import LayoutError, shortening_targets
    if not isinstance(error, (LayoutError, CommentError)):
        return {}
    index = int(patch.field[-1]) - 1
    details = dict(rejected_comment=error.page.points[index].model_dump())
    if isinstance(error, LayoutError):
        details["fit_targets"] = shortening_targets(error, packet["section"]["title"], [patch.field])
    elif error.field == patch.field and error.missing:
        clauses = [old if new is None else new for old, new in
                   zip(packet["editable_clauses"], patch.replacements, strict=True)]
        details["citation_gap"] = citation_gap(error, clauses, packet["grids"])
    return details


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
    comment = dict(text=text, label=patch.label, kind=patch.kind, source_names=patch.source_names, references=refs)
    errors = []
    if len(text) > POINT_TEXT_LIMIT:
        errors.append(f"The combined paragraph has {len(text)} characters, limit {POINT_TEXT_LIMIT}.")
    if len(refs) > POINT_REFERENCE_LIMIT:
        errors.append(f"{len(prior)} original citations, {len(remove)} removed, "
                      f"{len(add)} added. Reduce the total by {len(refs) - POINT_REFERENCE_LIMIT}.")
    if errors:
        raise PatchCapacityError(f"{patch.field}: " + " ".join(errors), patch.field, packet["previous"], comment)
    page["points"][index] = comment
    return PageDraft.model_validate(page)
