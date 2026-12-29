"""One source-grounded editorial pass before writing the two decision pages."""
from adaptive_document_agent.models.outline import DraftRecord, OutlineDraftCheck

from .calls import by_key, request
from .edits import FIELD_TASK
from .reading import source_numbers
from .revisions import requested_pages, sibling_copy


_TASK = """As the research author, inspect all evidence pages together before the decision is written.
Return one verdict per research question. Check every part of its question against the reader-facing
draft, table or chart. Read each claim's own original text. Headings and leads only locate evidence.
Do not invent a fact from a lead. There is no summary or closing yet. Identify material omissions,
overstatements, unsupported causes or ambiguous Chinese that would distort the later decision.
For a business description require the customer, use and actual stage of material offerings.
Distinguish segments from broader markets, any relevant regional or regulatory exceptions, and
issuer plans from outcomes. Look for material constraints on turning demand into cash.
For financial exhibits check the original dates, comparison periods, unit, column assurance,
noncash items, the distinction between a total and its main component, and what drives the result.
Where supplied, audit_alignment gives the actual horizontal positions on the PDF. A printed
marker belongs only to its aligned column. Never infer its position from flattened text or
assume the most recent column is unaudited. Unmarked columns assert no assurance status.
Compare annual and interim changes separately. Do not ask for mixed-duration columns in one
chart. Consider the full comparative table elsewhere in the draft before calling a period missing.
Trace each material expense to the exact subtotal that includes it. Look for offsetting factors
or a different driver in the latest period. Check whether a chart label names a component
precisely enough to distinguish it from the group-wide total. Where a deal or forecast is
conditional, compare the wording with the actual trigger, deadline and any exception.
An amount in a chart does not need repeating. Place balance and commitment details on the page for
the financial position, their effect on a forecast under funding, and key changes in cash flows with
their sources. Check all primary allocations, assumptions, voting conditions and waiver scope where
applicable. Never demand unavailable data. Avoid duplicating a disclosure on multiple pages.
On rejection give one precise, concise edit in Chinese covering all material problems, with the
original passage IDs or additional physical pages to check. Preserve important timing and scope.
Keep each reason under 240 Chinese characters. This is an editorial check only, never release approval."""


def _materials(report, reading, rows):
    visible = sibling_copy(report, reading, rows, set())
    questions, refs, whole = {}, set(), set()
    sections = {s.key: s for s in report.outline.research}
    for p in report.pages:
        evidence = [point.references for point in p.points]
        refs.update(k for point in evidence for k in point)
        exhibits = []
        for choice in p.rows:
            row = rows[choice.row]
            trace = reading.exhibit_trace(row)
            headers, values = trace.get("header_references", []), trace.get("row_references", [])
            if not headers or not values:
                whole.add(row.page)
            refs.update(headers)
            refs.update(values)
            exhibits.append(dict(label=choice.label, source=row.catalog()["series"], page=row.page,
                                 header=headers, cells=values, assurance=row.catalog()["assurance"]))
        questions[p.key] = dict(question=sections[p.key].question, visible=visible[p.key],
                                point_references=evidence, exhibits=exhibits,
                                pdf=source_numbers(p, reading, rows))
        if p.rows:
            # The page validator permits only rows of the same original grid.
            header = reading.exhibit_trace(rows[p.rows[0].row])
            if header.get("audit_alignment"):
                questions[p.key]["audit_alignment"] = header["audit_alignment"]
    by_key(report.pages, sections)
    return dict(audience=report.outline.audience, requested=questions,
                originals={k: reading.passages[k].text for k in sorted(refs)
                           if reading.passages[k].page not in whole},
                full_pages=reading.packet(whole),
                leads=[lead.model_dump() for lead in report.leads if lead.key in sections])


def draft_check(gateway, result, reading, rows, scopes):
    report = result.guided_report
    packet = _materials(report, reading, rows)

    def verify(answer):
        by_key(answer.verdicts, packet["requested"])
        for verdict in answer.verdicts:
            if not set(verdict.additional_pages) <= set(report.scanned):
                raise ValueError("Use only supplied physical source pages for edits")

    answer = request(gateway, OutlineDraftCheck, _TASK + FIELD_TASK, packet, verify, stage="report",
                     tokens=max(8192, 1536 * len(packet["requested"])))
    report.draft_check = DraftRecord(pages=[p.model_copy(deep=True) for p in report.pages],
                                     verdicts=answer.verdicts)
    feedback = {}
    for verdict in answer.verdicts:
        if not verdict.accepted:
            feedback[verdict.key] = [dict(role="author", **verdict.model_dump())]
            scopes[verdict.key].update(requested_pages(verdict, report.scanned))
    if feedback and gateway.settings.stop_on_first_error:
        raise ValueError("Editorial check requires changes to " + ", ".join(feedback))
    return feedback
