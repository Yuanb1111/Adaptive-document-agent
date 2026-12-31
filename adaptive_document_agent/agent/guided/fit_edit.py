"""Narrow an overlong draft to measured paragraphs without deleting an author's words."""
from dataclasses import replace
from itertools import product
from math import ceil
import re
from typing import Literal

from pydantic import Field, create_model

from adaptive_document_agent.models.outline import POINT_TEXT_LIMIT, OutlineCopyEdit, PageDraft, PrintedName
from adaptive_document_agent.services.guided_typography import (
    CHART_TEXT_WIDTHS, MAX_LABELS_ABOVE_COMMENT, TEXT_LINE_BUDGET, TEXT_LINE_LIMIT,
    ExhibitLayout, body_lines, bottom_width_for, compact_chart_frames, compact_header, extended_side_frame, text_measurement,
    table_frames,
)
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput

from .reading import number_literals, tokens
from .slide_copy import detail, slide_text
from .source_names import retained_names


class LayoutError(ValueError):
    """The entire proposed page passed local checks apart from its measured line count."""

    def __init__(self, message, page, grid):
        super().__init__(message)
        self.page = page
        self.grid = grid


FIT_TASK = """
Rewrite only the numbered comments in fit_targets for the Chinese slide in previous.
Rewrite only the FIRST paragraph. A pre-existing speaker detail after a newline is preserved
automatically and is not part of your answer. Never repeat it or rely on it to qualify the lead.
For each requested key return its complete shorter text and additional_names. The label, kind,
sources and other paragraphs stay fixed. Copy references only when the schema asks for them.
Read each point against its own cited passages. Write to the line target. Aim just below
aim_characters, including punctuation, spaces and Latin letters. Finish with a complete
Chinese declarative sentence ending in 。 Never append punctuation to a clipped list or fragment.
Retain the meaning of the existing wording and the corrections in this proposal. Check
material conditions, dates, amounts, attribution, scope and exceptions against original.
On revisions compare feedback, earlier_objections and point_changes with the complete current
paragraph in previous. Keep each supported correction in the shorter sentence. Do not revert to
the rejected text in before_revision. Treat these comparisons as fallible context only. Check
every part of the question again. When a list is exhaustive, retain every required member and
its scope. Keep contradictory accounts distinct. Remove filler before removing specifics.
On a retry use measured_fit to identify exactly which of your proposed paragraphs still
overflows. Preserve the paragraphs that fit and shorten the others to the new target.
Use reduce_by_characters to plan the total saving across the entire rejected paragraph.
Combine repeated subjects and dates where they govern the same facts. Recheck the final
sentence and references. Do not trim a fixed number of characters off the end.
Keep each proper name verbatim, but translate descriptive foreign-language metric labels
into precise, brief Chinese. Preserve each qualifier and cite the original. A reviewer's
quotation identifies evidence. Do not copy its long source-language wording or passage ID.
Do not introduce new facts. Group comparable figures under a shared period and unit,
avoid repeating the exhibit and remove redundant examples before essential qualifications.
Use only number_literals of THIS paragraph. They record the latest proposal, not evidence.
For any amount kept, copy its digits, sign, currency and scale without conversion. Check
the printed value in the cited original, even if a reviewer proposed a different scale.
Never add a new assurance claim. Leave an exhibit's column markers in the exhibit and
keep a dated balance's own qualification. Do not restore rejected wording from earlier_errors.
Never truncate a sentence, drop a material exception or invent an abbreviation to save space.
Names in this point's previous source_names are automatically retained only where still
printed verbatim. Keep their exact spelling. Never copy the old name list. Use [] for
additional_names unless the revised text displays an additional literal spelling. Declare
every such new spelling and verify it against this point's citations.
When fit_evidence is present, its dates are copied from this paragraph only. Keep the FULL
year at each dated balance and comparison, including month end. Never replace a full date
with an ambiguous bare month. Keep the duration and the base of an estimate. Do not guess
missing dates. Check any qualifications and keep complete sentences. Whole-sentence options
only describe physical fit. Use one verbatim ONLY if it still answers the question and all
review concerns. Otherwise write a shorter coherent paragraph. Do not repeat a reviewer's
wording when it misstates the original. Do not end on a dangling verb, amount or date.
"""


def fit_evidence(page, targets):
    """Offer only verbatim options. The writer decides whether any is sufficient."""
    evidence = {}
    for key, target in targets.items():
        point = page.points[int(key[-1]) - 1]
        if "\n" in point.text:
            point = point.model_copy(update={"text": slide_text(point.text)})
        dates = list(dict.fromkeys(re.findall(
            r"(?<!\d)(?:19|20)\d{2}(?:年(?:\d{1,2}月(?:\d{1,2}日|末|底)?|[上下]半年)?|-\d{2}-\d{2})",
            point.text)))
        sentences = [s for s in re.split(r"(?<=。)(?=[^”’）】」』])", point.text) if s]
        options = []
        if 1 < len(sentences) <= 8:
            for i in range(len(sentences)):
                option = "".join(sentences[:i] + sentences[i+1:])
                if (5 <= len(option) < len(point.text) and option.endswith("。")
                        and (len(point.references) > 1 or len(option) <= target["aim_characters"])
                        and option not in options and body_lines(
                            option, False, width=target["width"]) <= target["lines"]):
                    options.append(option)
        evidence[key] = dict(citations=point.references, dates=dates, number_literals=number_literals(point.text),
                             original_characters=len(point.text),
                             whole_sentence_options=sorted(options, key=len, reverse=True)[:3])
    return evidence


def fit_feedback(packet, response, error):
    """Measure rejected replacements independently, including mixed scripts and soft breaks."""
    if not isinstance(error, LayoutError):
        return {}
    measurements = {}
    for key, change in response.model_dump().items():
        target = packet["fit_targets"][key]
        text = change["text"]
        count = body_lines(text, False, width=target["width"])
        info = dict(lines=count, limit=target["lines"], characters=len(text))
        if count > target["lines"]:
            info["aim_characters"] = min(target["aim_characters"], max(
                5, int(.93 * len(text) * target["lines"] / count)))
            info["reduce_by_characters"] = max(0, len(text) - info["aim_characters"])
        measurements[key] = info
    return dict(measured_fit=measurements)


def fit_schema(page, targets):
    """Give each editable paragraph its own native size and citation constraints."""
    fields = {}
    for key, target in targets.items():
        point = page.points[int(key[-1]) - 1]
        refs = tuple(point.references)
        # A row, header and note can jointly establish a single claim. A
        # length-only edit must not detach any of those citations. Let the
        # writer finish the sentence, then check the actual rendered lines.
        suffix = len(point.text) - len(slide_text(point.text))
        maximum = POINT_TEXT_LIMIT - suffix if len(refs) > 1 else min(
            target["aim_characters"], POINT_TEXT_LIMIT-suffix)
        fields_for_point = dict(
            text=(str, Field(min_length=5, max_length=maximum, pattern=r"^[^\r\n]+。[）)】]?[”’」』]?$")),
            additional_names=(list[PrintedName], Field(max_length=16)))
        if len(refs) == 1:
            fields_for_point["references"] = (list[Literal[refs]], Field(min_length=1, max_length=1))
        bounded = create_model(f"ShortComment{key[-1]}", __base__=StrictStructuredOutput, **fields_for_point)
        fields[key] = (bounded, ...)
    return create_model(OutlineCopyEdit.__name__, __base__=StrictStructuredOutput, **fields)


def assemble_fit(page, targets, answer):
    """Rebuild the exact candidate. A character bound is never proof of actual line fit."""
    changes = answer.model_dump()
    if changes.keys() != targets.keys():
        raise ValueError("Return only the requested comments")
    draft = page.model_dump()
    for key, patch in changes.items():
        point = draft["points"][int(key[-1]) - 1]
        if patch.get("references", point["references"]) != point["references"]:
            raise ValueError("A length-only revision cannot change citations")
        if slide_text(point["text"]) == patch["text"]:
            raise ValueError(f"Rewrite {key}. The previous wording was returned unchanged and cannot fit.")
        if new := tokens(patch["text"]) - tokens(slide_text(point["text"])):
            raise ValueError(f"Shortening {key} introduced a new number: {sorted(new)}. "
                             "Keep literal figures with their original units. Never rescale to match the exhibit.")
        if note := detail(point["text"]):
            patch["text"] += "\n"+note
        names = retained_names(point["source_names"], point["label"], patch["text"])
        names.extend(patch.pop("additional_names"))
        point.update(patch, source_names=list(dict.fromkeys(names)))
    return PageDraft.model_validate(draft)


def _targets(points, lines, caps, widths):
    return {f"point_{i+1}": dict(lines=cap, width=widths[i],
                                aim_characters=max(5, int(.93 * len(points[i].text) * cap / lines[i])))
            for i, cap in enumerate(caps) if cap < lines[i]}


def _plan(lines, allowed, fits, *, limit=7):
    """Search the bounded line allocations, leaving at least one paragraph intact."""
    if fits(lines):
        return None
    choices = [range(max(2, ceil(.6 * n)), min(limit, n) + 1) if i in allowed and n > 2 else (n,)
               for i, n in enumerate(lines)]
    best = None
    for caps in product(*choices):
        if not fits(caps):
            continue
        losses = [(n - cap) / n for n, cap in zip(lines, caps, strict=True) if cap < n]
        if len(losses) == len(lines):
            continue
        score = (max(losses), sum(losses), len(losses))
        if best is None or score < best[0]:
            best = (score, caps)
    return best


def _exhibit_targets(page, grid, title, allowed):
    """Find a small edit using the renderer's actual frames, including its full-height charts."""
    points = page.points
    width = CHART_TEXT_WIDTHS[-1] if page.display == "chart" else 4.68
    side = tuple(body_lines(p.text, True, width=width) for p in points)
    dense = len(points) == 3 and compact_header(title, page.headline)
    frames = [ExhibitLayout(width, side, single_spaced=dense, top_shift=.35 if dense else 0.)]
    if len(points) == 3 and (page.display == "table" or
                             len(grid["series"]) * len(grid["periods"]) <= MAX_LABELS_ABOVE_COMMENT):
        bottom = bottom_width_for(points[-1].label)
        last = body_lines(points[-1].text, False, width=bottom)
        frames.append(replace(frames[0], below=True, bottom_width=bottom, lines=(*side[:2], last)))
    if page.display == "table" and dense:
        frames.extend(table_frames([p.text for p in points], grid, points[1].label, points[2].label))
    if page.display == "chart" and dense:
        frames.extend(compact_chart_frames([p.text for p in points], grid, points[1].label, points[2].label,
                                           first_label=points[0].label))
    if dense and (wide := extended_side_frame([p.text for p in points], page.display, grid,
                                             labels=[p.label for p in points])):
        frames.append(wide)

    best, targets = None, {}
    for frame in frames:
        if frame.fits:
            return {}
        if plan := _plan(frame.lines, allowed, lambda caps: replace(frame, lines=caps).fits):
            score, caps = plan
            if best is None or score < best:
                best = score
                targets = _targets(points, frame.lines, caps, [frame.width_for(i) for i in range(len(points))])
    return targets


def shortening_targets(error, title, editable):
    """Only reduce the scope when a complete layout can retain at least one comment verbatim."""
    page = error.page
    if any("\n" in p.text for p in page.points):
        page = page.model_copy(update={"points": [p.model_copy(update={"text": slide_text(p.text)})
                                                   for p in page.points]})
    points = page.points
    allowed = [i for i in range(len(points)) if
               {"page", "points", f"point_{i+1}"}.intersection(editable)]
    if getattr(page, "figure", None) and error.grid:
        from adaptive_document_agent.services.category_layout import category_layout
        frame = category_layout(error.grid)
        plan = _plan(frame.lines, allowed, lambda caps: sum(caps) <= frame.limit, limit=frame.limit)
        if plan:
            return _targets(points, frame.lines, plan[1], [frame.width]*len(points))
        return {}
    if page.display in {"chart", "table"} and error.grid:
        return _exhibit_targets(page, error.grid, title, allowed)
    if page.display == "text":
        width, lines = text_measurement([p.text for p in points], [p.label for p in points],
                                        title=title, headline=page.headline)
        plan = _plan(lines, allowed, lambda c: sum(c) <= TEXT_LINE_BUDGET and max(c) <= TEXT_LINE_LIMIT,
                     limit=TEXT_LINE_LIMIT)
        if plan:
            return _targets(points, lines, plan[1], [width] * len(points))
    return {}
