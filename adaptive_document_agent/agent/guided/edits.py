"""Restrict a correction to the fields the readers actually disputed, before validation."""
from adaptive_document_agent.models.outline import PageDraft


FIELD_TASK = """
Use edit_fields to identify exactly where a correction belongs. For an acceptance return [].
For each rejection give the smallest complete set. Use headline for the takeaway, point_1,
point_2 or point_3 for the corresponding numbered comment including its text and references.
Use points if comments must be added, removed or redistributed. Use labels alone for renaming
existing exhibit series. Use exhibit for a change of rows or display. Include any accompanying
comment that also needs a correction. Use page only for a cover or a genuine whole-page rewrite.
Combine all material corrections for each key in the same verdict. The next editor will preserve
the remaining fields. Do not treat an alternative phrasing or secondary statistic as a mandatory
addition when the same question is answered accurately. Check every material qualifier.
"""


def edit_scope(feedback):
    """A missing focus in an older or unscoped assessment permits a full new proposal."""
    if not feedback or any(not v.get("edit_fields") for v in feedback):
        return ["page"]
    union = {field for v in feedback for field in v["edit_fields"]}
    return ["page"] if "page" in union else sorted(union)


def proposed_edit(page, previous, allowed):
    """The proposal is assembled once. All evidence and all readers check the resulting version."""
    if not previous or "page" in allowed:
        return page
    old = PageDraft.model_validate(previous)
    if old.key != page.key:
        raise ValueError("An edit cannot change its question")
    current = old.model_copy(deep=True)
    current.evidence_note = page.evidence_note
    if "headline" in allowed:
        current.headline = page.headline
    prior_fields = {f"point_{i+1}" for i in range(len(old.points))}
    if "points" in allowed or prior_fields.issubset(allowed):
        # Each comment was opened by a reader. The author may separate a fact
        # from its qualification. Each still needs its own evidence and layout check.
        current.points = page.points
    else:
        if len(old.points) == 2 and "point_3" in allowed and len(page.points) == 3:
            current.points.append(page.points[2])
        for i in range(3):
            if f"point_{i + 1}" not in allowed:
                continue
            if i >= len(page.points) or len(page.points) != len(current.points):
                raise ValueError(f"Return exactly {len(current.points)} comments in the original order. "
                                 "Only individually addressed comments can change. Do not split a comment.")
            current.points[i] = page.points[i]
    if "exhibit" in allowed:
        current.display, current.rows = page.display, page.rows
    elif "labels" in allowed:
        labels = {choice.row: choice.label for choice in page.rows}
        if len(labels) != len(page.rows) or set(labels) != {choice.row for choice in old.rows}:
            raise ValueError("To rename a series retain every original row ID and change just its label")
        current.rows = [row.model_copy(update={"label": labels[row.row]}) for row in old.rows]
    return current
