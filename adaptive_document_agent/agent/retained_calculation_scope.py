"""Expose the publication calculator's exact primary inputs to each retained-page writer."""

from adaptive_document_agent.services.presentation_evidence import calculation_catalog


CALCULATION_SCOPE_RULES = (
    "For each finding use primary_calculations for derived claims based on its primary rows. "
    "An empty list permits reporting the supported levels without a derived figure. "
    "Analysis tasks and prior narratives can contain results ineligible for publication. "
    "Match the metric, period endpoints, calculation kind, signed value, unit and input observation IDs. "
    "For percentage-valued levels use the listed percentage-point change. Never calculate a CAGR "
    "or relative growth rate of those percentages. Use a calculated CAGR only for an eligible "
    "cagr entry with its exact annual endpoints. A source-reported CAGR needs its own bound cell. "
    "If using companions, include the corresponding allowed_companion_rows references in companion_ids. "
    "Use a companion-dependent calculation only when supplied in bound_calculations and supported by "
    "the actual combined page rows. Never borrow a calculation from another finding. "
)


def with_calculation_scope(packet, result):
    """Add per-finding publication options without changing the selection or its evidence."""
    by_id = {}
    for row in result.observations:
        # An ambiguous ID cannot identify an input, even if the last row looks usable.
        by_id[row.id] = row if row.id not in by_id else None
    findings = []
    for item in packet["findings"]:
        finding = dict(item)
        finding.pop("primary_calculations", None)
        if finding["selectable"]:
            ids = finding["observation_ids"]
            rows = [by_id.get(oid) for oid in ids]
            # Never compute on a convenient subset of an incomplete primary scope.
            complete = len(set(ids)) == len(ids) and all(row is not None for row in rows)
            finding["primary_calculations"] = list(calculation_catalog(rows).values()) if complete else []
        findings.append(finding)
    return dict(packet, findings=findings)
