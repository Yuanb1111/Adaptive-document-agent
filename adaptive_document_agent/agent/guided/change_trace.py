"""Show the author literal changes, without inferring whether an edit is justified."""
from difflib import SequenceMatcher


CLAIM_TASK = """
Check each clause including its verb against its own citations. Preserve who estimates, expects,
plans or undertakes the action. Identify the agreement, party and period that limit a right or an
exception. A current or exclusive status needs the source's as-of qualifier. Distinguish no
sales from no launch, and an unannounced plan from the absence of a plan. Keep each forecast
distinct from the actual base. Attribute the deciding party, paying party and intended customer.
For flows, separate gross receipts or payments from the reconciliation of a net amount. An expense
or the stated use of gross payments is not an allocation of net cash flow. When narrative and table
disagree, identify both and state the conflict, without guessing. If a paragraph mixes monetary
scales, repeat currency and scale at each switch, including the unit after a whole currency amount.
"""


def _changes(old, new):
    # Carry the original strings verbatim. The complete paragraphs alongside
    # these fragments are necessary to understand negation and adjacent units.
    match = SequenceMatcher(None, old, new, autojunk=False)
    return [dict(removed=old[i:j], added=new[k:m]) for tag, i, j, k, m in match.get_opcodes()
            if tag != "equal"]


def point_changes(before, after):
    """List edits and withdrawn citations per point, including changes of label or kind."""
    old, new = before["points"], after["points"]
    if len(old) != len(new):
        # Redistributing claims invalidates positional comparison. Only the
        # page-wide citation difference is unambiguous in this case.
        prior = {k for p in old for k in p["references"]}
        current = {k for p in new for k in p["references"]}
        return dict(redistributed=True, withdrawn=sorted(prior - current), added=sorted(current - prior))
    trace = {}
    for index, (left, right) in enumerate(zip(old, new, strict=True), 1):
        if left == right:
            continue
        previous, revised = set(left["references"]), set(right["references"])
        trace[f"point_{index}"] = dict(
            wording=_changes(left["text"], right["text"]),
            changed_fields=[k for k in ("label", "kind", "source_names") if left.get(k) != right.get(k)],
            withdrawn=sorted(previous - revised), added=sorted(revised - previous))
    return trace


CHANGE_TASK = """
Use point_changes as a literal comparison, never as evidence. Re-read both complete versions.
For each withdrawn reference, check whether the new sentence still asserts anything that relied
on that passage. Retaining the fact requires its specific evidence. For each text deletion or
replacement check what happened to its subject, date, estimate or plan, exceptions, currency and
scale. Verify each new phrase independently. If a correction changes no other claim, leave the
other clauses and references intact. Do not restore an error merely because it was present before.
"""
