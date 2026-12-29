"""Keep row addresses local to one physical table and column selection."""
from collections import defaultdict


def grid_groups(rows, allowed):
    """Give each set of comparable rows one address for this question only."""
    groups = defaultdict(list)
    for row in rows.values():
        if row.page in allowed:
            groups[row.signature].append(row)
    return {f"G{i}": group for i, group in enumerate(groups.values(), 1)}


def _same_print(row):
    """A navigation hint only. Even an exact reprint can be about a different entity."""
    return (row.signature[2], row.catalog()["series"], tuple(c.raw_value for c in row.cells))


def _options(group, chosen, display):
    """Offer only complete, unambiguous sets. Never substitute a different physical row."""
    if display == "chart" and not all(r.chartable for r in chosen):
        return []
    by_print = defaultdict(list)
    for row in group:
        by_print[_same_print(row)].append(row)
    answer = []
    for selected in chosen:
        if selected.signature == group[0].signature:
            answer.append(selected)
            continue
        matches = by_print[_same_print(selected)]
        if len(matches) != 1:
            return []
        answer.append(matches[0])
    if (len({r.id for r in answer}) != len(answer)
            or len({(c.row_id, c.column_id) for r in answer for c in r.cells}) != sum(len(r.cells) for r in answer)):
        return []
    return [r.id for r in answer]


def grid_conflict(rows, allowed, chosen, display):
    """Tell the author which addresses conflict, without changing choices or approving evidence."""
    groups = grid_groups(rows, allowed)
    selected = {r.id for r in chosen}
    parts, candidates = [], []
    for key, group in groups.items():
        used = [row.id for row in group if row.id in selected]
        if not used:
            continue
        scope = f"{key} (PDF {group[0].page})"
        parts.append(scope + ": " + ", ".join(used))
        if ids := _options(group, chosen, display):
            candidates.append(scope + " [" + ", ".join(ids) + "]")
    guidance = ("Rows must differ but share one original table, scale, period and assurance grid. "
                "You mixed " + " / ".join(parts) + ". Select every row from ONE grid_id, including "
                "table_only markers. The same dates, labels or numbers do not permit mixing.")
    if candidates:
        guidance += (" Single-grid candidates in submitted order with identical printed labels, values, "
                     "units and period codes: " + " OR ".join(candidates) +
                     ". These are navigation only. Verify the entity, statement, dates and notes on the "
                     "original page before selecting. Keep the source references for the actual claims.")
    else:
        guidance += " Re-read one grid and choose its supported metrics. Do not assume equivalent rows."
    return guidance
