"""Bound visible copy to original passages and immutable row choices before review."""
from functools import partial
import re
import unicodedata

from adaptive_document_agent.models.outline import OutlineCopy, OutlineCover

from .assurance import check_assurance
from .calls import by_key, request, together
from .draft_check import draft_check
from .edits import edit_scope, proposed_edit
from .grid_selection import grid_groups
from .printed_markers import align_printed_rows
from .reading import MissingNumbers, check_literals, number_locations, source_numbers
from .revisions import EDIT_TASK, revision_checks, sibling_copy
from .revision_check import review_corrections
from .rows import check_exhibit, selected_rows
from .synthesis import AUTHORS, DECISION_TASK, decision_material, decision_scope


def _plain(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def _clean(text):
    if not text.strip() or any(ord(c) < 32 for c in text):
        raise ValueError("Use one nonempty plain line per visible field")


def check_identity(identity, reading, allowed):
    _clean(identity.subject)
    passages = reading.resolve(identity.references, allowed)
    source = _plain(" ".join(p.text for p in passages))
    if _plain(identity.subject) not in source or _plain(identity.dated) not in source:
        raise ValueError("Copy the full subject and printed date verbatim from the cited passages")
    if identity.dated:
        _clean(identity.dated)


def check_page(section, page, reading, rows, allowed):
    _clean(page.headline)
    check_exhibit(section, page, rows, allowed)
    from adaptive_document_agent.services.text_capacity import wrap_copy
    if len(wrap_copy(page.headline, 8.91, 18)) > 2:
        raise ValueError("Fit the takeaway into two short lines, preserving its meaning")
    from adaptive_document_agent.services.guided_typography import body_lines, exhibit_layout, text_heights
    errors = []
    try:
        check_assurance(page, reading, selected_rows(page, rows))
    except ValueError as exc:
        errors.append(str(exc))
    if page.rows:
        layout = exhibit_layout([point.text for point in page.points], page.display)
        if not layout.fits:
            last = body_lines(page.points[-1].text, False)
            capacity = ("Three side comments share 9 lines, maximum 4 per comment. Alternatively use "
                        "8 side lines and 2 wide lines, or 7 side lines and 3 wide lines for the last "
                        f"comment. It currently needs {last} wide lines. Aim for 45–55 characters per comment."
                        if len(page.points) == 3 else
                        "Two comments share 10 lines, maximum 7 per comment. Aim for 65–80 characters.")
            errors.append(f"The comments need {layout.lines} lines at 16pt. {capacity} "
                          "Keep the relevant conditions and units. Remove duplicated figures already shown "
                          "in the exhibit or a related page. Shorten the longest editable comment. "
                          "Do not repeat the entire calculation or drop the basis of an estimate.")
        elif (layout.below and page.display == "chart"
              and len(page.rows) * len(rows[page.rows[0].row].cells) > 9):
            errors.append("Too many data labels above a full-width third comment. Shorten the comments "
                          "to 45 characters each for a full-height chart, or choose a suitable table.")
    else:
        try:
            text_heights([point.text for point in page.points])
        except ValueError as exc:
            errors.append(str(exc))
    if not re.search(r"[\u3400-\u9fff]", page.headline):
        raise ValueError("Write the finding in Chinese")
    if len({point.label for point in page.points}) != len(page.points):
        raise ValueError("Each point needs a distinct short label")
    proofs = []
    for i, point in enumerate(page.points, 1):
        _clean(point.label)
        _clean(point.text)
        try:
            passages = reading.resolve(point.references, allowed)
            check_literals(point.label + " " + point.text, passages,
                           column_dates=reading.column_dates(point.references))
            proofs.extend(passages)
        except MissingNumbers as exc:
            matches = number_locations(reading, allowed, exc.values)
            hints = {k: v[:8] for k, v in matches.items()}
            errors.append(f"Point {i}: {exc}. Possible locations in supplied originals: {hints}. "
                          "Check entity, exact metric, year, forecast status, sign, currency and scale "
                          "before citing. If none match, remove the unsupported claim.")
        except ValueError as exc:
            errors.append(f"Point {i}: {exc}. When mentioning a calendar date more than once, "
                          "repeat the FULL year each time, including any month-end reference.")
    if errors:
        raise ValueError(f"{section.key}: " + " | ".join(errors))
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
Answer the actual question from the original evidence, not a summary of the section. Use an informative
headline of at most 32 Chinese characters. Give two or three different points with short labels and
approximately 45-75 Chinese characters each. Prefer one main comparison per point. Separate unrelated
figures, use the source's unit once for a like-for-like range and distinguish scale from market share.
Include the strongest numbers and their dates, units, scope,
assumptions and direction. Explain the material driver when the source provides it. Distinguish facts,
management estimates, third-party forecasts and your interpretation. One point should state an
implication, a falsifying condition or a decision-relevant limitation. Avoid slogans, generic advice,
exclamation, Markdown, colon labels, footnote numbers, source IDs in prose or procedural language.
Use a qualitative headline. Put key numerical evidence in the points. Keep evidence_note qualitative
without addresses or digits. Never put a passage ID in a chart. Use only row IDs from grids.
Use the exact disclosed product or entity name. Keep the original if no official translation is shown.
When comparing interim periods, name both explicitly, including the duration for each. Use natural
Chinese instead of internal period codes. A flow occurs over a stated period. A closing balance is
as of a date. Spell out source quantities given in words in Chinese words too. For dates from
different years state the year at every mention. Never use the year of a baseline as an as-of date.
Use only the original source passages for facts. Each point cites its own specific IDs, including the
table header, relevant numbers, surrounding conditions and period when needed. Each references entry
must be one bare key copied from passages, without labels or commentary. A header and a data row can
be in different passages on the same page. Cite both. For an exhibit amount, check row_references
for that row ID and header_references in the same grid. Read the original passages and check the
column and metric before citing them. A citation for the page without the actual value is insufficient.
If a requested correction lists possible locations, re-read those exact passages.
Preserve supported points and use at most six distinct references per point. Cite other sections for
counterevidence. Page numbers, record IDs, the draft and review notes are not evidence. Never claim an
item is absent from the entire document based on a local omission. Do not invent ratios, sums, target
prices or conversions. Keep digit strings verbatim. Use Chinese dates only for exact dates in the
cited passages. When the year, month and day are split across a table, cite the complete table
header using the supplied header_references and verified period_ends, or use the original year
and duration without adding a specific day. Use the full year and date in figures from different
snapshots. In a forecast, state the actual base date and its assumptions separately from any later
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
For a chart or table prefer TWO points, each under 80 Chinese characters. If the evidence
needs a third distinct explanation use three short points of about 45–55 characters each,
preferably nine side lines total. A distinct third condition can also sit below the exhibit.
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
If a requested dataset is unavailable, use the closest supported alternative, state the material limit
on the page, and explain the choice in evidence_note. For synthesis and conclusion compare evidence
across topics, include a credible counterargument and a decision-changing condition, and avoid repetition.
When editing, fix each objection against the originals. Keep other material qualifications.
If the exhibit shows the exact figures, use the limited space beside it for explanations and
qualifiers. Remove repeated numbers before cutting a necessary condition or attribution.
Use topic_plan to determine which evidence belongs on this page. Cover every material part of your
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
        groups.append(group)
    return groups


def _draft(gateway, result, section, reading, rows, allowed, feedback, previous, context, companion=None):
    operation = AUTHORS.get(section.kind, OutlineCopy)
    task = _TASK
    references = None
    editable = edit_scope(feedback)

    def check(answer):
        page = by_key(answer.pages, [section.key])[section.key]
        page = proposed_edit(page, previous, editable)
        answer.pages[0] = page
        align_printed_rows(page, rows)
        if references is not None:
            unseen = {key for p in page.points for key in p.references} - references
            if unseen:
                raise ValueError(f"Use only original passages in this decision packet. Unseen IDs: {sorted(unseen)}")
        check_page(section, page, reading, rows, allowed)
        if section.kind == "synthesis":
            from adaptive_document_agent.services.executive_brief import validate_executive_brief
            errors = validate_executive_brief(executive_brief(page, reading), result)
            if errors:
                raise ValueError(" ".join(errors[:3]) + " Use original signed units, dates and complete quotation IDs.")

    packet = dict(audience=result.guided_report.outline.audience, focus=result.profile.analysis_focus,
                  section=section.model_dump(),
                  reading_plan=next((r.model_dump() for r in result.guided_report.routes
                                     if r.key == section.key), None),
                  grids=_catalog(rows, allowed, reading) if section.visual != "text" else [],
                  feedback=feedback, previous=previous, other_pages=context)
    if feedback:
        packet["editable_fields"] = editable
        packet["revision_checks"] = revision_checks(
            result.guided_report, section.key, feedback, reading, allowed)
        task += EDIT_TASK
    if section.kind in AUTHORS:
        sources = context
        if companion:
            packet["companion"] = companion
            sources = [*context, companion]
        concerns = [*packet.get("revision_checks", {}).get("earlier_objections", ()), *(feedback or ())]
        packet["original"], packet["selected_rows"] = decision_material(
            reading, rows, allowed, sources, previous, concerns)
        references = decision_scope(packet)
        task += DECISION_TASK
    else:
        packet["topic_plan"] = {s.key: s.title for s in result.guided_report.outline.sections}
        packet["original"] = reading.packet(allowed)
    # Keep the bounded visible page size while allowing for reasoning about
    # all cited facts and simultaneous review corrections.
    tokens = (24_576 if feedback else 16_384) if operation is OutlineCopy else 8_192
    return request(gateway, operation, task, packet, check, stage="report",
                   tokens=tokens, attempts=4).pages[0]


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
        # Keep diagnostically useful drafts after every completed group.
        # These remain unapproved and cannot be resumed or published.
        width = max(1, min(3, gateway.discovery_workers))
        for start in range(0, len(requested), width):
            peers = (sibling_copy(report, reading, rows, set(concerns) - updated)
                     if concerns and requested[0].kind not in AUTHORS else {})
            jobs = [partial(_draft, gateway, result, s, reading, rows, scopes[s.key],
                            concerns.get(s.key), previous[s.key].model_dump() if s.key in previous else None,
                            {k: v for k, v in peers.items() if k != s.key} if peers else context,
                            companion) for s in requested[start:start + width]]
            for page in together(gateway, jobs):
                previous[page.key] = page
                updated.add(page.key)
            report.pages = [previous[s.key] for s in outline.sections if s.key in previous]
            progress(f"{label} ({min(start + width, len(requested))}/{len(requested)})")

    write_group(outline.research, "Writing analysis from checked source rows and passages", feedback)
    if not editing:
        progress("Checking the research drafts together before writing the decision")
        corrections = draft_check(gateway, result, reading, rows, scopes)
        if corrections:
            updated.clear()
            write_group(outline.research, "Editing evidence pages before decision writing", corrections)
    elif any(section.key in feedback for section in outline.research):
        progress("Checking the revisions against prior wording, objections and original evidence")
        corrections = review_corrections(gateway, report, reading, rows, scopes, feedback)
        if corrections:
            updated.difference_update(corrections)
            write_group(outline.research, "Restoring missing qualifications in disputed fields", corrections)
    for section in reversed(outline.synthesis):
        write_group([section], "Writing the evidence-bound executive briefing and conclusion", feedback)
