"""Decision writers receive the complete cited passages behind the research findings."""
import re

from adaptive_document_agent.models.outline import OutlineSynthesis, OutlineConclusion

from .reading import byte_size


AUTHORS = {"synthesis": OutlineSynthesis, "conclusion": OutlineConclusion}

DECISION_TASK = """
Write the actual decision page yourself. Other pages are working findings and navigation,
never evidence. Read their original passages and the selected financial rows independently.
Do not infer a date from FY or an interim code. Use original signs and amount units. For any
negative amount copy the original parentheses or minus sign even if the text calls it a loss.
Retain the actual as-of qualifier. If liquidity is material, distinguish the latest verified
balance from the date, pricing scenario and consumption assumptions behind any runway estimate.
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
        for key in re.findall(r"P[1-9]\d{0,6}\.[1-9]\d{0,6}", feedback_item["reason"]):
            if key in reading.passages and reading.passages[key].page in allowed:
                cited.add(key)
    if not full <= allowed or any(reading.passages[k].page not in allowed for k in cited):
        raise ValueError("Decision evidence outside the permitted page scope")
    source = []
    for record in reading.packet(full | {reading.passages[k].page for k in cited}):
        if record["page"] not in full:
            record["passages"] = {k: v for k, v in record["passages"].items() if k in cited}
        source.append(record)
    return source, exhibits


def decision_scope(packet):
    # Bound the data before the wire-level admission check. Reserve room for
    # both skills, schema, request framing, JSON escaping and error feedback.
    if byte_size(packet) > 150_000:
        raise ValueError("The decision evidence exceeds the compact authoring packet")
    return {ref for page in packet["original"] for ref in page["passages"]}
