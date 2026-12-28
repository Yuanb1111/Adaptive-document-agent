"""Re-author only the rejected members of a selection, keeping display and proof in sync."""
from .chart_driver_periods import driver_periods
from .chart_exhibit_evidence import display_evidence
from .chart_passages import ExhibitPassages
from .exhibit_author import ExhibitEvidence, ExhibitRejection, planned_exhibits
from .exhibit_declarations import restored_decisions
from .exhibit_facts import compile_exhibit
from .exhibit_plan import Authorship
from .exhibit_restatements import exhibit_assurance
from .report_requirements import instruction_messages


def _reviewed_proofs(previous, proofs, notes, result=None):
    """A rewrite may change prose, but may not erase a review note's original page."""
    updated = list(proofs)
    required = {n["page"] for n in notes}
    if result is not None:
        from .review_list_evidence import list_quote
        from .review_source_notes import ReviewSourceNote
        for raw in notes:
            note = ReviewSourceNote.model_validate(raw)
            if list_quote(note, result, required | {q.page for q in previous.all_context_evidence}):
                required.update(q.page for q in previous.all_context_evidence
                                if q.page == note.page + 1 and ' '.join(q.text.split()) in note.sentence)
    missing = required - {q.page for q in updated}
    if missing:
        # Only carry already-bound quotations from this finding. No page
        # suggested by a writer or reviewer can extend the evidence boundary.
        # Source-note rendering still verifies the sentence and each cell.
        updated.extend(q for q in previous.all_context_evidence if q.page in missing)
    return updated


def revise_planned(gateway, result, context, selection, record, linked, issues, drivers_only, *,
                   wording_errors=None):
    from .chart_interpretation import _raw_rows

    displays = {iid: (result, fields[1]) for iid, fields in linked.items()}
    restored_decisions(selection, record, context, displays=displays)
    decisions = {d.insight_id: d for d in selection.decisions if d.page}
    if not issues.keys() <= decisions.keys():
        raise ValueError("The reviewer must identify selected exhibits")
    refs = {f"f{i}": iid for i, iid in enumerate(issues, 1)}
    source = ExhibitPassages(context["source_pages"])
    entries, catalog, endpoints, rendered, prior = {}, {}, {}, {}, {}
    for ref, iid in refs.items():
        primary = linked[iid][1]
        entries[ref] = dict(insight=dict(id=iid), observation_ids=list(primary))
        chart_id = record.get("approved_chart_ids", {}).get(iid)
        chart = next((c for c in getattr(result, "charts", ()) if c.id == chart_id), None)
        display = rendered[ref] = display_evidence(result, entries[ref], context["source_rows"], chart=chart)
        if set(display.companion_ids) != set(decisions[iid].page.companion_ids):
            raise ValueError("Revised facts cannot change the displayed comparison")
        rows = _raw_rows(result, primary)
        endpoints[ref] = {}
        catalog[ref] = dict(rows=rows, companion_rows=_raw_rows(result, set(display.companion_ids)),
                            printed_comparison=display.comparison, printed_rate=display.rate,
                            displayed_assurance=exhibit_assurance(rows),
                            driver_periods=driver_periods(result, primary, display.companion_ids,
                                                         evidence=endpoints[ref]))
        prior[ref] = Authorship.model_validate(record["fact_bindings"][iid]["authorship"])
    packet = dict(owners={ref: dict(finding=catalog[ref], issue=issues[iid], previous=prior[ref].model_dump(),
                                    retained_disclosures=record.get("review_source_notes", {}).get(iid, []))
                          for ref, iid in refs.items()}, original_passages={k: q.text for k, q in source.items()})
    requirements = instruction_messages(result.profile, purpose="correcting source-reviewed exhibit interpretations")
    evidence = ExhibitEvidence(endpoints, {o.id: o for o in result.observations}, result.document.pages,
                               result, entries)
    if wording_errors is not None:
        from .exhibit_decision_repair import repair_decision_copy
        authored = repair_decision_copy(gateway, refs, prior, source, requirements, issues, wording_errors)
    else:
        correction = None
        for attempt in range(3):
            try:
                authored = planned_exhibits(gateway, list(refs), {}, catalog, source, evidence, packet, requirements, (),
                                            retained=prior if drivers_only else None, correction=correction)
                break
            except ExhibitRejection as exc:
                if drivers_only or attempt == 2:
                    raise
                correction = exc.with_traceback(None)
    revised = {}
    for page in authored.pages:
        ref = page.finding
        iid = refs[ref]
        options = catalog[ref]["driver_periods"]
        facts = compile_exhibit(page, source, options, endpoints[ref],
                                primary=entries[ref]["observation_ids"],
                                observations=evidence.observations, pages=evidence.pages)
        bound = rendered[ref].bind(page, catalog[ref]["rows"], facts)
        if bound.problems:
            raise ValueError(" ".join(bound.problems))
        old = decisions[iid].page
        proofs = _reviewed_proofs(old, facts.proofs, record.get("review_source_notes", {}).get(iid, ()), result)
        revised[iid] = type(old).model_validate(dict(title=old.title, companion_ids=old.companion_ids,
            message=bound.message(facts.narrative), source_context=list(facts.drivers), context_evidence=proofs))
        decisions[iid].reason = facts.decision.text
        record["fact_bindings"][iid] = facts.record()
        record["driver_periods"][iid] = options
        repeated = record.setdefault("repeated_display_evidence", {})
        repeated.pop(iid, None)
        if bound.evidence:
            repeated[iid] = bound.evidence
    return revised
