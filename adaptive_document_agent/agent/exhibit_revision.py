"""Re-author only the rejected members of a selection, keeping display and proof in sync."""
from .chart_driver_periods import driver_periods
from .chart_exhibit_evidence import display_evidence
from .chart_passages import ExhibitPassages
from .exhibit_author import ExhibitEvidence, planned_exhibits
from .exhibit_declarations import restored_decisions
from .exhibit_facts import compile_exhibit
from .exhibit_plan import Authorship
from .exhibit_restatements import exhibit_assurance
from .report_requirements import instruction_messages


def revise_planned(gateway, result, context, selection, record, linked, issues, drivers_only):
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
        display = rendered[ref] = display_evidence(result, entries[ref], context["source_rows"])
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
    packet = dict(owners={ref: dict(finding=catalog[ref], issue=issues[iid], previous=prior[ref].model_dump())
                          for ref, iid in refs.items()}, original_passages={k: q.text for k, q in source.items()})
    requirements = instruction_messages(result.profile, purpose="correcting source-reviewed exhibit interpretations")
    evidence = ExhibitEvidence(endpoints, {o.id: o for o in result.observations}, result.document.pages,
                               result, entries)
    authored = planned_exhibits(gateway, list(refs), {}, catalog, source, evidence, packet, requirements, (),
                                retained=prior if drivers_only else None)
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
        revised[iid] = old.model_copy(update=dict(message=bound.message(facts.narrative),
                                      source_context=list(facts.drivers), context_evidence=list(facts.proofs)))
        decisions[iid].reason = facts.decision.text
        record["fact_bindings"][iid] = facts.record()
        record["driver_periods"][iid] = options
        repeated = record.setdefault("repeated_display_evidence", {})
        repeated.pop(iid, None)
        if bound.evidence:
            repeated[iid] = bound.evidence
    return revised
