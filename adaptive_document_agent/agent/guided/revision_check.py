"""Catch lost facts and missed edits while the disputed fields are still open."""
from adaptive_document_agent.models.outline import DraftRecord, OutlineRevisionCheck, PageDraft

from .change_trace import CHANGE_TASK, CLAIM_TASK, point_changes
from .checks import check_questions
from .display import page_content
from .edits import edit_scope
from .positioned_numbers import with_positions
from .revisions import narrative, requested_pages, revision_checks


_TASK = """Before sending the revised research pages back to the three readers, compare each
requested.before with requested.after. Check each objection against the originals, then check the
edited wording. Look for loss of an essential entity, scope, exception, driver, comparison base,
expiry, date, unit or denominator while making room for a requested detail. Check that time periods,
actual amounts, estimates and cash vs accounting effects remain distinct. Use the original grid
alignment for assurance. Preserve unchallenged facts unless the original disproves them.
Compare the whole original answer to the revised answer, including items in a series and the
last line of a continued list. Flag an edit that substitutes a duplicated amount or a new
detail for a required item, accounting treatment or condition. A cited but no longer visible
answer is missing. A reason for an objection does not prove the requested change was made.
Flag only a material unresolved objection or a new error caused by the change, within editable_fields.
Do not start another search for interesting facts, ask for more examples, duplicate a schedule from
another page or repeat a correction contradicted by the evidence. Earlier objections and drafts are
fallible context. Passage text and original table rows are the only evidence. If the wording already
resolves the issue, accept this edit. This check has no release authority.
Return one verdict for every requested key. For a rejection give a short usable replacement in
Simplified Chinese, original passage IDs, and any additional scanned physical pages needed. State
which wording it replaces. Keep major qualifications and name any redundant words to remove.
Keep reasons under 240 Chinese characters. Do not rewrite fields outside the original dispute.
For acceptance return [] for edit_fields. For rejection identify just the fields in after
that still require a correction. Use the smallest subset of editable_fields. For a single
comment name point_1, point_2 or point_3 in its CURRENT position, even when points or page
was originally open. Do not reopen a resolved objection or ask to move a correct fact that
is already visible in another comment. Verify the complete assembled answer."""


def _comparison(report, reading, rows, scopes, feedback):
    sections = {s.key: s for s in report.outline.research}
    prior = ({p["key"]: p for p in report.history[-1]["pages"]} if report.history else
             {p.key: p.model_dump() for p in report.draft_check.pages})
    requested, others, refs, whole = {}, {}, set(), set()

    def snapshot(page):
        from .category_exhibit import figure_refs
        copy = page_content(sections[page.key], page, reading, rows)
        refs.update(figure_refs(page, reading))
        evidence = [item.references for item in page.points]
        refs.update(k for group in evidence for k in group)
        exhibits = []
        for choice in page.rows:
            row = rows[choice.row]
            trace = reading.exhibit_trace(row)
            for field in ("header_references", "row_references"):
                if not trace.get(field):
                    whole.add(row.page)
                refs.update(trace.get(field, []))
            exhibits.append(dict(page=row.page, label=choice.label, name=row.catalog()["series"],
                                 header=trace.get("header_references"), row=trace.get("row_references")))
        item = dict(visible=copy, point_references=evidence, exhibits=exhibits)
        if page.rows:
            item["audit_alignment"] = reading.exhibit_trace(rows[page.rows[0].row]).get("audit_alignment")
        return item

    for page in report.pages:
        key = page.key
        if key not in sections:
            continue
        if key not in feedback:
            others[key] = page_content(sections[key], page, reading, rows)
            continue
        checks = revision_checks(report, key, feedback[key], reading, scopes[key])
        refs.update(checks["mentioned_passages"])
        requested[key] = dict(question=sections[key].question, editable_fields=edit_scope(feedback[key]),
                              objections=feedback[key], earlier=checks["earlier_objections"],
                              point_changes=point_changes(prior[key], page.model_dump()),
                              before=snapshot(PageDraft.model_validate(prior[key])), after=snapshot(page))
    return dict(requested=requested, other_pages=narrative(others),
                originals={k: reading.passages[k].text for k in sorted(refs)
                           if reading.passages[k].page not in whole}, full_pages=reading.packet(whole))


def review_corrections(gateway, report, reading, rows, scopes, feedback):
    """One bounded check. It cannot open another page or expand the readers' edit permissions."""
    packet = with_positions(reading, _comparison(report, reading, rows, scopes, feedback))
    keys = packet["requested"].keys()

    votes = check_questions(gateway, OutlineRevisionCheck, _TASK + CLAIM_TASK + CHANGE_TASK,
                            packet, report.scanned)
    record = DraftRecord(pages=[p.model_copy(deep=True) for p in report.pages if p.key in keys],
                         verdicts=votes)
    if report.history:
        report.history[-1]["revision_check"] = record.model_dump()
    else:
        report.draft_revision = record
    corrections = {}
    for v in votes:
        if v.accepted:
            continue
        issues = feedback[v.key]
        reminder = dict(v.model_dump(), role="author")
        corrections[v.key] = [*issues, reminder]
        scopes[v.key].update(requested_pages(v, report.scanned))
    if corrections and gateway.settings.stop_on_first_error:
        raise ValueError("Research corrections still need work: " + ", ".join(corrections))
    return corrections
