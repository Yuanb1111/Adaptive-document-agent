"""Reword only clauses containing an unverified spelling, using their own original sources."""
from pydantic import Field, create_model

from adaptive_document_agent.models.outline import OutlineCopyEdit, PageDraft, Point, PrintedName
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput

from .point_edit import editable_clauses
from .source_names import _appears


NAME_TASK = """
Correct the visible Chinese wording in every entry of rewrite. Each unavailable_names spelling
is absent as a continuous name. Do not repeat it, even when the table seems to show its parts.
Return a complete replacement string under each requested key. No null or unchanged entry.
Keep the sentence punctuation. For a label use a short topic. Other clauses stay verbatim.
Use original, the actual evidence cited by this comment. A verified spelling is a locator only.
Where the evidence permits, identify the responsible party by its exact continuous spelling
and describe the documented activity, status or use in Chinese without naming the unverified
product or entity. Preserve the date, scope, conditions and comparison. Never join adjacent
columns or guess a translation. If attribution cannot be established, say what remains unknown.
Return source_names for the ENTIRE revised comment, including unchanged clauses and label.
Include only names actually visible in that final wording. You cannot add or change citations.
"""


def name_packet(page, field, unavailable, original):
    """The numbered slots preserve duplicates and the original punctuation boundaries."""
    previous = page.model_dump()
    point = previous["points"][int(field[-1]) - 1]
    clauses = editable_clauses(dict(previous=previous, editable_fields=[field]))
    parts = {"label": point["label"], **{f"clause_{i}": s for i, s in enumerate(clauses, 1)}}
    names = sorted(n for n in unavailable if any(_appears(n, s) for s in parts.values()))
    if not names:
        return None
    rewrite = {k: s for k, s in parts.items() if any(_appears(n, s) for n in names)}
    cited = {k: text for p in original for k, text in p["passages"].items() if k in point["references"]}
    if set(cited) != set(point["references"]):
        return None
    verified = {n: [k for k, s in cited.items() if _appears(n, s)] for n in point["source_names"]}
    # A separate citation gap needs the ordinary editing contract, which
    # allows the author to add passages before the names are checked again.
    if any(not refs and n not in names for n, refs in verified.items()):
        return None
    return dict(editable_fields=[field], unavailable_names=names, original=cited, rewrite=rewrite,
                parts=parts, verified_spellings={n: refs for n, refs in verified.items() if refs})


def name_schema(packet):
    fields = {key: (str, Point.model_fields["label"] if key == "label" else Field(min_length=1, max_length=320))
              for key in packet["rewrite"]}
    return create_model(OutlineCopyEdit.__name__, __base__=StrictStructuredOutput, **fields,
                        source_names=(list[PrintedName], Field(max_length=16)))


def assemble_names(page, packet, answer):
    """Never edit the original, move a citation, or substitute a name in Python."""
    draft = page.model_dump()
    point = draft["points"][int(packet["editable_fields"][0][-1]) - 1]
    changes = answer.model_dump()
    point["source_names"] = changes.pop("source_names")
    if changes.keys() != packet["rewrite"].keys():
        raise ValueError("Rewrite only the requested fragments")
    parts = dict(packet["parts"], **changes)
    point["label"] = parts.pop("label")
    point["text"] = "".join(parts.values())
    return PageDraft.model_validate(draft)
