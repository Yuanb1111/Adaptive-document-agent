"""Decision writers receive the complete cited passages behind the research findings."""
from collections import defaultdict

from adaptive_document_agent.models.outline import OutlineSynthesis, OutlineConclusion

from .reading import byte_size, encoded
from .revisions import mentioned_passages


AUTHORS = {"synthesis": OutlineSynthesis, "conclusion": OutlineConclusion}

DECISION_TASK = """
Write the actual decision page yourself. Other pages are working findings and navigation,
never evidence. Read their original passages and the selected financial rows independently.
This decision has no speaker notes. Each point.text must be ONE continuous paragraph.
When selected_rows has a shared_axis, look it up in financial_axes for that row's period
order, page, unit, assurance markers and header. Keep each row's own raw values and citations.
Use no line break, escaped newline or speaker_detail even if the research examples use them.
Plan for 12 lines in total. For three points aim for 65–85 Chinese characters per point,
allowing extra space for English names. Give each point a different role in the decision.
Do not infer a date from FY or an interim code. Use original signs and amount units. For any
negative amount copy the original parentheses or minus sign even if the text calls it a loss.
Retain the actual as-of qualifier. If liquidity is material, distinguish the latest verified
balance from the date, pricing scenario and consumption assumptions behind any runway estimate.
State whether the disclosed inputs support independent reconciliation. When they do not, attribute
the estimate and keep that limitation with it on each decision page that relies on it. Do not
derive an alternative duration or new numbers. Distinguish estimates with and without new funds.
The summary must give a clear conditional stance at the document date, its strongest support,
the strongest contrary evidence and the material pricing limit. The conclusion must name the
next verifiable milestone, a financial test, and what would reverse the decision. Give the
reader a concrete action and explain why it follows. Keep the distinction between a decision
to pursue research and a recommendation to invest. Never invent a target, an estimate or
a threshold. Cite actual passage IDs only from original, including on a revision.
When a companion page is supplied, verify its stance and each independent reason to stop or
proceed against the underlying passages. Carry all material conditions into the paired decision.
Distinguish the commercial milestone from the ability to finance operations until that milestone.
The companion is a draft for consistency checking, never a source. Keep a common basis for dates,
company and product names, units and comparison periods. Avoid duplicating the same paragraph.
Check the decision deadline against the dates of the next events. If evidence becomes available
only after an offering closes, it can inform subsequent research or a secondary-market decision,
never a subscription at the original offer price. Give the action possible at publication and
keep later reassessment separate. Never imply that an indicative issue price remains available.
"""


def decision_material(reading, rows, allowed, context, previous, feedback):
    """Use whole claim passages. Preserve explicit review requests and the original grid context."""
    cited, full, exhibits = set(), set(), {}
    for page in [*context, *([previous] if previous else [])]:
        cited.update(k for point in page["points"] for k in point["references"])
        if page.get("figure"):
            from adaptive_document_agent.models.outline import CategoryChoice
            from .category_exhibit import material, resolve_figure
            choice = CategoryChoice.model_validate(page["figure"])
            c = resolve_figure(choice, reading)
            cited.update(c.references)
            exhibits[c.identifier] = material(c, choice)
        for choice in page["rows"]:
            row = rows[choice["row"]]
            trace = reading.exhibit_trace(row)
            if not trace.get("row_references") or not trace.get("header_references"):
                full.add(row.page)
            cited.update(trace.get("row_references", ()))
            cited.update(trace.get("header_references", ()))
            exhibits[row.id] = dict(**row.catalog(), **{k: trace[k] for k in
                ("header_references", "row_references", "period_ends", "audit_alignment") if k in trace})
    for feedback_item in feedback or ():
        full.update(feedback_item.get("additional_pages", ()))
        cited.update(mentioned_passages(feedback_item["reason"], reading, allowed))
    if not full <= allowed or any(reading.passages[k].page not in allowed for k in cited):
        raise ValueError("Decision evidence outside the permitted page scope")
    source = []
    for record in reading.packet(full | {reading.passages[k].page for k in cited}):
        if record["page"] not in full:
            record["passages"] = {k: v for k, v in record["passages"].items() if k in cited}
        source.append(record)
    return source, exhibits


_COMMON = ("page", "table", "unit", "context", "periods", "assurance", "period_ends",
           "header_references", "audit_alignment")


def compact_decision(packet):
    """Factor repeated table metadata while preserving every cited passage and authored claim.

    Neither display labels nor matching values make rows interchangeable. Compare all the
    header fields, including the source table, dated axis and physical marker coordinates.
    Keep the previous draft and the companion intact for revision and consistency checks.
    """
    if byte_size(packet) <= 130_000:
        return packet
    exhibits = dict(packet["selected_rows"])
    grouped = defaultdict(list)
    for key, row in exhibits.items():
        if {"row", "page", "table", "periods", "raw"} <= row.keys():
            shared = {k: row[k] for k in _COMMON if k in row}
            grouped[encoded(shared)].append(key)
    axes = {}
    for identifiers in grouped.values():
        if len(identifiers) < 2:
            continue
        first = exhibits[identifiers[0]]
        axis = "axis_" + str(len(axes)+1)
        axes[axis] = {k: first[k] for k in _COMMON if k in first}
        for key in identifiers:
            exhibits[key] = dict({k: v for k, v in exhibits[key].items() if k not in _COMMON},
                                 shared_axis=axis)
    result = dict(packet)
    if axes:
        result.update(financial_axes=axes, selected_rows=exhibits)
    # The choice rationale is author-only. Names in the research copy are still present in
    # full, including speaker notes. The decision author supplies its own name inventory.
    context = []
    for draft in packet["other_pages"]:
        page = {k: v for k, v in draft.items() if k != "evidence_note"}
        page["points"] = [{k: v for k, v in p.items() if k != "source_names"} for p in draft["points"]]
        context.append(page)
    result["other_pages"] = context
    if byte_size(result) > 146_000:
        # Omit redundant navigation before a large retry. Keep the assigned question and
        # priorities, every original passage keyed by physical page, and every claimed value.
        result["original"] = [{k: v for k, v in record.items() if k != "headings"}
                              for record in packet["original"]]
        if "priorities_by_key" in result and "section" in result:
            result["priorities_by_key"] = {k: v for k, v in result["priorities_by_key"].items()
                                           if k == result["section"]["key"]}
    return result if byte_size(result) < byte_size(packet) else packet


def decision_scope(packet):
    # Bound the data before the wire-level admission check. Reserve room for
    # both skills, schema, request framing, JSON escaping and error feedback.
    if byte_size(packet) > 150_000:
        raise ValueError("The decision evidence exceeds the compact authoring packet")
    return {ref for page in packet["original"] for ref in page["passages"]}
