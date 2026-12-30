"""Bound visible copy to original passages and immutable row choices before review."""
from functools import partial
import re
import unicodedata

from adaptive_document_agent.models.outline import OutlineCopy, OutlineCopyEdit, OutlineCover, PageDraft
from adaptive_document_agent.services.calendar_claims import UnsupportedCalendarLabel

from .assurance import check_assurance
from .calls import by_key, request, research_workers, together
from .change_trace import CHANGE_TASK, CLAIM_TASK
from .display import page_content
from .draft_check import draft_check
from .draft_schema import draft_schema, native_reporting
from .edits import edit_scope, overflow_feedback, proposed_edit, revision_layout, scoped_copy_edit
from .fit_edit import FIT_TASK, LayoutError, shortening_targets
from .grid_selection import grid_groups
from .point_edit import CommentError, POINT_TASK, assemble_point, citation_gap, editable_clauses, point_schema
from .positioned_numbers import with_positions
from .printed_markers import align_printed_rows
from .printed_precision import restore_printed_percentages
from .reading import MissingNumbers, check_literals, missing_number_hint, source_numbers
from .revisions import EDIT_TASK, revision_checks, sibling_copy
from .routing import priority_map
from .revision_check import review_corrections
from .rows import check_exhibit, selected_rows, signed_order
from .source_names import MissingNames, check_point_names, check_removed_names, name_correction, name_locations
from .synthesis import AUTHORS, DECISION_TASK, decision_material, decision_scope


def _plain(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _clean(text):
    if not text.strip() or any(ord(c) < 32 for c in text):
        raise ValueError("Use one nonempty plain line per visible field")


def check_ending(text):
    """Reject a dangling list or long cut-off claim before requesting a reader's vote."""
    copy = text.rstrip().rstrip("）)】]”’」』\"'").rstrip()
    if copy.endswith(tuple("、，,；;：:/…")) or (len(text) >= 180 and not copy.endswith(tuple("。！？.!?"))):
        raise ValueError("Finish the sentence with its condition and a full stop. Remove repetition "
                         "and rewrite more briefly. Never leave a trailing list or a partial claim.")


def check_identity(identity, reading, allowed):
    _clean(identity.subject)
    passages = reading.resolve(identity.references, allowed)
    source = _plain(" ".join(p.text for p in passages))
    if _plain(identity.subject) not in source or _plain(identity.dated) not in source:
        raise ValueError("Copy the full subject and printed date verbatim from the cited passages")
    if identity.dated:
        _clean(identity.dated)


_GROUPED_PERIOD = (
    "If the source gives several periods with one end date, remove inferred years and dates. "
    "Keep the whole group as printed (截至…的…个年度，依次为…), with the original count, "
    "endpoint, units and amounts in source order. Do not attach an unrelated date. ")


def check_page(section, page, reading, rows, allowed, *, supplied_refs=None, unavailable_names=None):
    _clean(page.headline)
    check_exhibit(section, page, rows, allowed)
    from adaptive_document_agent.services.text_capacity import wrap_copy
    if len(wrap_copy(page.headline, 8.91, 18)) > 2:
        raise ValueError("Fit the takeaway into two short lines, preserving its meaning")
    from adaptive_document_agent.services.guided_typography import displayed_exhibit_layout, text_heights
    errors = []
    overflow = None
    grid = None
    try:
        check_assurance(page, reading, selected_rows(page, rows))
    except ValueError as exc:
        errors.append(str(exc))
    if page.rows:
        count = sum(len(rows[choice.row].cells) for choice in page.rows)
        content = page_content(section, page, reading, rows)
        grid = content["grid"]
        layout = displayed_exhibit_layout(content)
        if not layout.fits:
            overflow = (overflow_feedback(page, layout, section.title, count) +
                        "Keep the relevant conditions and units. Remove duplicated figures already shown "
                        "in the exhibit or a related page. Shorten the longest editable comment. "
                        "Do not repeat the entire calculation or drop the basis of an estimate.")
    else:
        try:
            text_heights([point.text for point in page.points])
        except ValueError as exc:
            overflow = str(exc)
    if not re.search(r"[\u3400-\u9fff]", page.headline):
        raise ValueError("Write the finding in Chinese")
    if len({point.label for point in page.points}) != len(page.points):
        raise ValueError("Each point needs a distinct short label")
    proofs, failed_points = [], set()
    missing_numbers = {}
    page_error = bool(errors) or bool(overflow)
    for i, point in enumerate(page.points, 1):
        before = len(errors)
        _clean(point.label)
        _clean(point.text)
        try:
            check_ending(point.text)
        except ValueError as exc:
            errors.append(f"Point {i}: {exc}")
        try:
            passages = reading.resolve(point.references, allowed)
        except ValueError as exc:
            errors.append(f"Point {i}: {exc}")
            failed_points.add(i)
            continue
        try:
            check_point_names(point, passages)
        except MissingNames as exc:
            hints = name_locations(reading, allowed, exc.names, references=supplied_refs)
            if unavailable_names is not None:
                unavailable_names.update(n for n, refs in hints.items() if not refs)
            errors.append(f"Point {i}: {exc} " + name_correction(hints))
        except ValueError as exc:
            errors.append(f"Point {i}: {exc}")
        try:
            check_literals(point.label + " " + point.text, passages,
                           column_dates=reading.column_dates(point.references))
            proofs.extend(passages)
        except MissingNumbers as exc:
            missing_numbers[i] = exc.values
            hint = missing_number_hint(reading, allowed, exc.values, references=supplied_refs)
            if any(re.fullmatch(r"(?:19|20)\d{2}", v) and v + "年" in point.text for v in exc.values):
                hint = _GROUPED_PERIOD + hint
            errors.append(f"Point {i}: {exc}. {hint}"
                          "Check entity, exact metric, year, forecast status, sign, currency and scale "
                          "before citing. If none match, remove the unsupported claim.")
        except UnsupportedCalendarLabel as exc:
            errors.append(f"Point {i}: {exc}. This label is already explicit but unsupported. "
                          f"Calendar labels in this point's citations (up to 12): {list(exc.available[:12])}. "
                          + _GROUPED_PERIOD)
        except ValueError as exc:
            errors.append(f"Point {i}: {exc}. When mentioning a calendar date more than once, "
                          "repeat the FULL year each time, including any month-end reference.")
        if len(errors) > before:
            failed_points.add(i)
    if errors:
        message = f"{section.key}: " + " | ".join(([overflow] if overflow else []) + errors)
        if not page_error and len(failed_points) == 1:
            index = next(iter(failed_points))
            raise CommentError(message, page, index, missing=missing_numbers.get(index, ()), grid=grid)
        raise ValueError(message)
    check_literals(page.headline, proofs,
                   column_dates=reading.column_dates(ref for p in page.points for ref in p.references))
    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
    supported = {number for p in page.points for field in (p.label, p.text)
                 for number in PresentationPlanValidator._numbers(field)}
    if PresentationPlanValidator._numbers(page.headline) - supported:
        raise ValueError("Use a qualitative headline or repeat its exact number within a supported point")
    for choice in page.rows:
        _clean(choice.label)
        if page.display == "chart" and re.match(r"(?:\{?=|(?:https?|ftp)://|(?:mailto|internal|external):)",
                                                choice.label.strip(), re.I):
            raise ValueError("Use a plain metric label without a formula or link")
        check_literals(choice.label, [reading.pages[rows[choice.row].page]])
    if section.visual in {"table", "chart"} and not page.rows:
        # A reason alone cannot discard an available exhibit. A genuinely
        # incompatible topic requires a visible limitation and independent review.
        if not any(p.kind == "limitation" for p in page.points):
            raise ValueError("Select a compatible exhibit or state the specific source limitation on the page")
    if section.kind in {"conclusion", "synthesis"} and not any(
            p.kind in {"condition", "limitation"} for p in page.points):
        raise ValueError("The decision needs an explicit condition or limitation")
    if overflow:
        raise LayoutError(f"{section.key}: {overflow}", page, grid)


def _cover(gateway, report, reading, allowed, feedback):
    return request(gateway, OutlineCover,
        "Identify the document subject. Copy its full official Chinese name when printed, otherwise "
        "use the exact original. Copy the printed publication date verbatim, not a financial period, "
        "offer timetable or today's date. Leave dated empty only when unavailable. Supply specific "
        "passage IDs for both. Each references entry is a bare key copied exactly from passages. "
        "Do not append labels or comments. Cite each key once, even if it supports both fields. "
        "Prefer the publication page over a historical reference. Use the issuer, not a sponsor, affiliate or adviser.",
        dict(question=report.outline.sections[0].question, evidence=reading.packet(allowed), feedback=feedback),
        lambda answer: check_identity(answer.identity, reading, allowed), stage="report", tokens=3072).identity


_TASK = """Write the specified research page for a decision maker in natural, precise Simplified Chinese.
Use priorities_by_key as a map of the most important tests chosen before writing. Check the tests
for this key against the actual source and show the answer in the visible points or exhibit.
When another topic owns a detailed comparison, give its consequence here, with any qualifier
needed for this claim. The original question still applies. A planned test can be mistaken or
inapplicable. Never assert anything from a question, lead or plan without the original evidence.
Answer the actual question from the original evidence, not a summary of the section. Use an informative
headline of at most 32 Chinese characters. Give two or three different points with short labels,
about 65–90 characters per point for text and 45–65 beside an exhibit. Prefer one main comparison
per point. Separate unrelated
figures, use the source's unit once for a like-for-like range and distinguish scale from market share.
End each comment with a complete sentence and 。. Shorten by rewriting, never by cutting the end.
Preserve the difference between a deadline (by), a date (on), and an expected period (during).
When space is tight, replace secondary details with the necessary condition instead of appending it.
Include the strongest numbers and their dates, units, scope,
assumptions and direction. Explain the material driver when the source provides it. Distinguish facts,
management estimates, third-party forecasts and your interpretation. One point should state an
implication, a falsifying condition or a decision-relevant limitation. Avoid slogans, generic advice,
exclamation, Markdown, colon labels, footnote numbers, source IDs in prose or procedural language.
Use a qualitative headline. Put key numerical evidence in the points. Keep evidence_note qualitative
without addresses or digits. Never put a passage ID in a chart. Use only row IDs from grids.
For every point list in source_names each proper name shown in that label or text: people,
shareholders, companies, counterparties, advisers, brands and products. List each visible spelling
including aliases separately, or [] if there are none. Copy each verbatim from that point's cited
passages. When the originals are in another language, keep those literal names inside the Chinese
sentence. Do not transliterate, translate or shorten names from memory. A bilingual pair requires
evidence for BOTH spellings. Do not add a name in the headline that is absent from the points.
Names must be continuous strings in the cited passages. If line wrapping interleaves columns,
use the intact name of the responsible organization and its verified activity or stage instead
of splicing fragments into a product name. Never guess who is responsible from proximity.
When comparing interim periods, name both explicitly, including the duration for each. Use natural
Chinese instead of internal period codes. A flow occurs over a stated period. A closing balance is
as of a date. Spell out source quantities given in words in Chinese words too. For dates from
different years state the year at every mention. Never use the year of a baseline as an as-of date.
Use only the original source passages for facts. Each point cites its own specific IDs, including the
table header, relevant numbers, surrounding conditions and period when needed. When a sentence runs
across passage boundaries, read its continuation and cite all parts needed to support the claim,
including any quantity written out in words. An incomplete sentence cannot establish its ending.
Each references entry
must be one bare key copied from passages, without labels or commentary. A header and a data row can
be in different passages on the same page. Cite both. For an exhibit amount, check row_references
for that row ID and header_references in the same grid. Read the original passages and check the
column and metric before citing them. A citation for the page without the actual value is insufficient.
If a requested correction lists possible locations, re-read those exact passages.
Preserve the exact support for each statement. Use the smallest sufficient set of distinct original
passages, at most eight per point and at most six in a synthesis. Cite other sections for
counterevidence. Page numbers, record IDs, the draft and review notes are not evidence. Never claim an
item is absent from the entire document based on a local omission. When an estimate cannot be
independently verified, explain which inputs would be needed. Do not assert that they were omitted.
Distinguish a binding ceiling or floor from a conditional expectation. Attach entity, unit, effective
date and assumptions directly to each amount, comparison, approval scope and scenario. Do not
substitute a different metric or a derived difference for a requested reported value.
Do not invent ratios, sums, target
prices or conversions. Keep digit strings verbatim, including every decimal zero before a
percent sign. Never round or shorten amounts. A table and its notes may use different
scales. For a note in whole currency units retain the full figure and currency, including all
trailing zeros. Do not convert it to thousands to match a table. Use Chinese dates only for exact dates in the
cited passages. When the year, month and day are split across a table, cite the complete table
header using the supplied header_references and verified period_ends, or use the original year
and duration without adding a specific day. Use the full year and date in figures from different
snapshots. Do not share one month and day between two years. In a forecast, state the actual
base date and its assumptions separately from any later
balance. Identify unverified periods as such without assuming they are audited. The exhibit marks
unaudited columns. For a flow exhibit let the renderer show audit markers on each column.
Omit audit wording in the headline and both points for these flows. Never extend a single
column's status to its neighbours. If quoting a separate unaudited balance, put its exact full date, amount and
qualification together in one sentence and cite its header, marker and row. Preserve the
printed currency, scale, percentage and approximations. Express negative values as losses/outflows and
don't treat dashes as zero. Distinguish interim and annual periods and unknown assurance from unaudited.
Keep any "latest practicable date" qualifier distinct from publication. Preserve exclusions in
post-issue ownership and valuation, including allotment assumptions. When using a pro forma figure
give its actual assurance and adjustment basis. Distinguish trial use from paid orders and sales.
Separate the market segment, region and cumulative stock from new sales. State commissioned
forecasts as such. Explain a cost or loss with its actual drivers, separating noncash effects
from operating cash flows. Employee expense can include noncash compensation. Label a monetary
amount as a cost, not a headcount. Name the actual related-party counterparty when discussing a
transaction. Use the exhibit for figures and the points for causes or constraints.
Test the exact boundary of each claim. Name a segment when stating market leadership or approval,
give material local exceptions to broad rules, and limit a waiver to the parties and activities
it actually covers. Attach each planned date to its own event. Describe dependencies as conditions.
An expense incurred during a period did not necessarily increase. A principal component of a cost
does not equal the total. Explain the biggest change with the underlying line items when disclosed.
State which items are noncash. In a cash flow analysis distinguish the causes of operating,
investing and financing movements. For allocations pair every amount with exactly one unambiguous
purpose or explicitly grouped set of purposes. Keep planned allocations in the future tense.
For a chart or table prefer two comments of 65–80 characters or three of 45–65 characters.
Keep their total near 180 characters. A distinct third condition can sit below the exhibit.
For a text page plan for about 300 characters in total. Do not fill space with examples.
Each point needs its own specific citations. For text use
display=text, rows=[]. First select ONE grid_id and check its source page, scope and periods.
Every row ID must belong to that same grid_id, including table_only rows. Cross-checking
another page is useful but never mix IDs across grids, even for a repeated statement.
Return the original row IDs only, without the grid_id. For visual=table choose 3–5 relevant rows, preferably
spanning both annual and interim comparatives. For an overview include both annual and interim
columns wherever jointly available. A table_only row can contain both printed dashes and amounts.
Use its full row ID alongside numeric peers of this same grid in a table. Never treat a dash as zero.
For visual=chart choose 1–3 chartable rows in ONE grid, using the comparable period subset. Prefer
a flow statement to an unrelated balance sheet when the question asks about actual movements.
Choose the most informative comparable series. A text summary alone is inadequate where those rows exist.
For auto use only a genuinely informative exhibit, otherwise text. Row labels should be concise Chinese
metric names (no numbers or units). Never provide your own values. All selected rows share the same grid.
Check direction separately for each row before summarising several changes together. If supplied,
signed_order gives one numeric comparison sign per adjacent pair of raw values in printed order
(< means left value is smaller than right). Verify the dates yourself. Distinguish an increase
in a signed value from an increase in the magnitude of a loss. Never print the comparison codes.
If a requested dataset is unavailable, use the closest supported alternative, state the material limit
on the page, and explain the choice in evidence_note. For synthesis and conclusion compare evidence
across topics, include a credible counterargument and a decision-changing condition, and avoid repetition.
When editing, fix each objection against the originals. Keep other material qualifications.
If the exhibit shows the exact figures, use the limited space beside it for explanations and
qualifiers. Remove repeated numbers before cutting a necessary condition or attribution.
Use topic_plan to determine which evidence belongs on this page. Check the evidence_leads against
original, including the less prominent limitations and contrary disclosures. Leads and the reading
plan are navigation only, not evidence. For several related offerings or scenarios, account for
each material one. Name the exact scope next to each claim, including any approval, time limit or
exception. Explain a change using a matching comparison and distinguish a driver from an offset.
Cover every material part of your
question, including the strongest exception or dependency. Do not shift your own answer to a sibling.
Use exact dates each time. Do not repeat a balance schedule on a flows page. Focus on how changes
in that balance affect operations and management assumptions. Keep underlying balances, restrictions
and commitments together on their assigned page. Where results are not yet available, identify the
customer, use and stage of each material offering and the practical conditions for conversion.
Before returning, check your wording against the original, including who paid, the comparison base,
the scope of any approval, what was estimated, and whether the cited evidence supports the verb.
"""


def _catalog(rows, allowed, reading):
    groups = []
    for grid_id, members in grid_groups(rows, allowed).items():
        first = members[0].catalog()
        group = dict(grid_id=grid_id, **{
            k: first[k] for k in ("page", "unit", "periods", "assurance", "chartable")})
        for row in members:
            cell = row.catalog()
            trace = reading.exhibit_trace(row)
            if row is members[0]:
                group.update({k: trace[k] for k in ("header_references", "printed_header", "header_span",
                                                    "period_ends", "audit_alignment")
                              if k in trace})
            if trace.get("row_references"):
                group.setdefault("row_references", {})[row.id] = trace["row_references"]
            key = "table_only" if cell.get("table_only") else "choices"
            group.setdefault(key, []).append([row.id, cell["series"], cell["raw"]])
            if order := signed_order(row):
                group.setdefault("signed_order", {})[row.id] = order
        groups.append(group)
    return groups


def _draft(gateway, result, section, reading, rows, allowed, feedback, previous, context, companion=None):
    operation = AUTHORS.get(section.kind, OutlineCopy)
    task = _TASK + CLAIM_TASK
    references = None
    editable = edit_scope(feedback)
    checked = None
    # Local to this one evidence packet. A later reviewer may open new primary sources.
    unavailable_names = set()

    def prior_layout(candidate, fields):
        grid = None
        if candidate["display"] == "table":
            grid = page_content(section, PageDraft.model_validate(candidate), reading, rows)["grid"]
        return revision_layout(candidate, fields, title=section.title, table_grid=grid,
                               chart_labels=sum(len(rows[r["row"]].cells) for r in candidate["rows"]))

    def check(answer):
        nonlocal checked
        if "editable_clauses" in packet:
            page = assemble_point(packet, answer)
        else:
            page = by_key(answer.pages, [section.key])[section.key]
        page = proposed_edit(page, previous, editable)
        check_removed_names(page, unavailable_names)
        align_printed_rows(page, rows)
        if references is not None:
            unseen = {key for p in page.points for key in p.references} - references
            if unseen:
                raise ValueError(f"Use only original passages in this decision packet. Unseen IDs: {sorted(unseen)}")
        page = restore_printed_percentages(page, reading, allowed)
        check_page(section, page, reading, rows, allowed, supplied_refs=references,
                   unavailable_names=unavailable_names)
        if section.kind == "synthesis":
            from adaptive_document_agent.services.executive_brief import validate_executive_brief
            errors = validate_executive_brief(executive_brief(page, reading), result)
            if errors:
                raise ValueError(" ".join(errors[:3]) + " Use original signed units, dates and complete quotation IDs.")
        checked = operation.model_validate({"pages": [page.model_dump()]}).pages[0]

    packet = dict(audience=result.guided_report.outline.audience, focus=result.profile.analysis_focus,
                  section=section.model_dump(),
                  priorities_by_key=priority_map(result.guided_report),
                  reading_plan=next((r.model_dump() for r in result.guided_report.routes
                                     if r.key == section.key), None),
                  grids=_catalog(rows, allowed, reading) if section.visual != "text" else [],
                  feedback=feedback, previous=previous, other_pages=context)
    if feedback:
        packet["editable_fields"] = editable
        packet["previous_layout"] = prior_layout(previous, editable)
        packet["revision_checks"] = revision_checks(
            result.guided_report, section.key, feedback, reading, allowed)
        task += EDIT_TASK
        if "point_changes" in packet["revision_checks"]:
            task += CHANGE_TASK
    if section.kind in AUTHORS:
        sources = context
        if companion:
            packet["companion"] = companion
            sources = [*context, companion]
        concerns = [*packet.get("revision_checks", {}).get("earlier_objections", ()), *(feedback or ())]
        packet["original"], packet["selected_rows"] = decision_material(
            reading, rows, allowed, sources, previous, concerns)
        packet = with_positions(reading, packet)
        references = decision_scope(packet)
        task += DECISION_TASK
    else:
        packet["topic_plan"] = {s.key: s.title for s in result.guided_report.outline.sections}
        packet["evidence_leads"] = [dict(pages=lead.pages, relevance=lead.relevance)
                                    for lead in result.guided_report.leads
                                    if lead.key == section.key and set(lead.pages) <= allowed]
        packet["original"] = reading.packet(allowed)
        packet = with_positions(reading, packet)
    task += ("\nRead the final text of EACH point in isolation before listing source_names. "
             "Include every visible name. Exclude names only in evidence, deleted words, a different "
             "point or a previous draft. Check the final clauses against that point's own citations. "
             "Use topic labels, avoiding names in a label. A translated name, even inside a label, "
             "requires its own literal occurrence. Distinguish intended use from approval scope.")
    if section.kind not in AUTHORS:
        packet["question_parts"] = [s for s in re.split(r"(?<=[。！？；])", section.question) if s]
        task += ("\nBefore writing allocate space to every item in question_parts. Verify each "
                 "listed subpart in the original, including the final one. For an exhaustive list, "
                 "preserve all entries, amounts and bases across continuations before elaborating "
                 "on a subset. If evidence is insufficient, say what cannot be established. "
                 "Before returning, read only the visible comments and exhibit against each part. "
                 "An answer only in evidence_note, a citation, or an earlier version is missing.")
    # Keep the bounded visible page size while allowing for reasoning about
    # all cited facts and simultaneous review corrections.
    tokens = (24_576 if feedback else 16_384) if operation is OutlineCopy else 8_192
    if operation is OutlineCopy and feedback and scoped_copy_edit(previous, editable):
        operation = OutlineCopyEdit

    def repair_draft(error, remaining):
        if not native_reporting(gateway):
            return None
        instructions = task
        if isinstance(error, LayoutError):
            targets = shortening_targets(error, section.title, editable)
            if not targets:
                return None
            instructions += FIT_TASK
            target = list(targets)
        elif isinstance(error, CommentError) and {"page", "points", error.field}.intersection(editable):
            targets, target = {}, [error.field]
        else:
            return None
        candidate = error.page.model_dump()
        # Reopen the failed comments on this exact attempt. All other text,
        # series and citations remain frozen and must pass check() again.
        fix = dict(packet, previous=candidate, editable_fields=target, validation_error=str(error)[:2500])
        if targets:
            fix["fit_targets"] = targets
        if unavailable_names:
            fix["unavailable_names"] = sorted(unavailable_names)
        if clauses := editable_clauses(fix):
            fix["editable_clauses"] = clauses
            if isinstance(error, CommentError) and error.missing:
                fix["citation_gap"] = citation_gap(error, clauses)
            contract = point_schema(fix)
            instructions += POINT_TASK
        else:
            contract = draft_schema(gateway, OutlineCopyEdit, fix)
            instructions += "\nReturn one complete page in pages. Only editable_fields can change."
        if not targets:
            fix["previous_layout"] = prior_layout(candidate, target)
        else:
            fix.pop("previous_layout", None)

        def verify_patch(reply):
            patch = (assemble_point(fix, reply) if clauses else by_key(reply.pages, [section.key])[section.key])
            check(OutlineCopy(pages=[proposed_edit(patch, candidate, target)]))

        request(gateway, contract, instructions +
                "\nResolve validation_error within the open fields of this latest proposal. "
                "Other requested edits already present in previous must stay intact. "
                "Re-read the cited passages. Keep the original conditions. "
                "Never infer a source from the error message.",
                fix, verify_patch, stage="report", tokens=tokens, attempts=remaining)
        return operation(pages=[checked])

    if operation is OutlineCopyEdit and native_reporting(gateway) and (clauses := editable_clauses(packet)):
        packet["editable_clauses"] = clauses
        schema = point_schema(packet)
        task += POINT_TASK
    else:
        schema = draft_schema(gateway, operation, packet)
    shape = ("" if "editable_clauses" in packet else
             "\nReturn one object with a pages array containing exactly one page under the requested key.")
    # A revision of several fields also returns a complete proposal. Narrow a
    # failed revision against that proposal, not the superseded pre-edit draft.
    # A single-comment patch is already scoped and has its own retry contract.
    can_narrow = operation in (OutlineCopy, OutlineCopyEdit) and "editable_clauses" not in packet
    request(gateway, schema, task + shape, packet, check, stage="report", tokens=tokens, attempts=4,
            localized_repair=repair_draft if can_narrow else None)
    return checked


def executive_brief(page, reading):
    from adaptive_document_agent.models.executive_brief import BriefQuote, ExecutiveBrief, ExecutiveBriefItem
    return ExecutiveBrief(title=page.headline, items=[
        ExecutiveBriefItem(label=point.label, text=point.text,
            evidence=[BriefQuote(page=p.page, text=p.text.strip()) for p in reading.resolve(point.references)])
        for point in page.points])


def write_pages(gateway, result, reading, rows, scopes, feedback, progress):
    """Synthesis follows evidence pages; accepted siblings are immutable on correction."""
    report = result.guided_report
    outline = report.outline
    cover = outline.sections[0].key
    previous = {p.key: p for p in report.pages}
    editing = bool(feedback)
    if not editing or cover in feedback:
        report.identity = _cover(gateway, report, reading, scopes[cover], feedback.get(cover))
    updated = set()

    def write_group(sections, label, concerns):
        requested = [s for s in sections if not concerns or s.key in concerns]
        if not requested:
            return
        progress(label + f" ({len(requested)})")
        context, companion = [], None
        if requested[0].kind in AUTHORS:
            material = [previous[s.key] for s in outline.research]
            context = [p.model_dump() for p in material]
            # The closing conditions inform the opening. A disputed prior
            # version is never used as the companion of a new decision.
            peer = next(s for s in outline.synthesis if s.key != requested[0].key)
            if peer.key in previous and (peer.key not in concerns or peer.key in updated):
                companion = previous[peer.key].model_dump()
                material.append(previous[peer.key])
            cited = {n for p in material for n in source_numbers(p, reading, rows)}
            for section in requested:
                scopes.setdefault(section.key, set()).update(cited)
        # Keep completed drafts for diagnosis on the caller's thread. They
        # remain unapproved and cannot be resumed or published.
        completed = 0

        def save(page):
            nonlocal completed
            completed += 1
            previous[page.key] = page
            updated.add(page.key)
            report.pages = [previous[s.key] for s in outline.sections if s.key in previous]
            progress(f"{label} ({completed}/{len(requested)})")

        # Initial drafts are mutually independent. During a revision each
        # group needs a consistent snapshot of the already corrected siblings.
        width = research_workers(gateway) if concerns else len(requested)
        for start in range(0, len(requested), width):
            peers = (sibling_copy(report, reading, rows, set(concerns) - updated)
                     if concerns and requested[0].kind not in AUTHORS else {})
            jobs = [partial(_draft, gateway, result, s, reading, rows, scopes[s.key],
                            concerns.get(s.key), previous[s.key].model_dump() if s.key in previous else None,
                            {k: v for k, v in peers.items() if k != s.key} if peers else context,
                            companion) for s in requested[start:start + width]]
            together(gateway, jobs, on_completed=save)

    write_group(outline.research, "Writing analysis from checked source rows and passages", feedback)
    changes = feedback
    if not editing:
        progress("Checking the research drafts together before writing the decision")
        changes = draft_check(gateway, result, reading, rows, scopes)
        if changes:
            updated.clear()
            write_group(outline.research, "Editing evidence pages before decision writing", changes)
    if any(section.key in changes for section in outline.research):
        progress("Checking the revisions against prior wording, objections and original evidence")
        corrections = review_corrections(gateway, report, reading, rows, scopes, changes)
        if corrections:
            updated.difference_update(corrections)
            write_group(outline.research, "Restoring missing qualifications in disputed fields", corrections)
    for section in reversed(outline.synthesis):
        write_group([section], "Writing the evidence-bound executive briefing and conclusion", feedback)
