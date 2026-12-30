"""Restrict a correction to the fields the readers actually disputed, before validation."""
from adaptive_document_agent.models.outline import PageDraft
from adaptive_document_agent.services.guided_typography import (
    TEXT_LINE_BUDGET, TEXT_LINE_LIMIT, body_lines, bottom_width_for, compact_header, exhibit_layout,
)


FIELD_TASK = """
Use edit_fields to identify exactly where a correction belongs. For an acceptance return [].
For each rejection give the smallest complete set. Use headline for the takeaway, point_1,
point_2 or point_3 for the corresponding numbered comment including its label, text and references.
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


def scoped_copy_edit(previous, editable):
    """Keep substantive rewrites, new comments and exhibit choices on the full author route."""
    if not previous or not editable:
        return False
    points = {f"point_{i + 1}" for i in range(len(previous["points"]))}
    return set(editable) <= points | {"headline", "labels"} and not points.issubset(editable)


def revision_layout(previous, allowed, *, title="", chart_labels=0, table_grid=None):
    """Expose actual prior wrapping and the space left after read-only paragraphs."""
    texts = [p["text"] for p in previous["points"]]
    if previous["display"] == "text":
        lines = [max(2, body_lines(text, False)) for text in texts]
        limits, total, below = [TEXT_LINE_LIMIT] * len(texts), TEXT_LINE_BUDGET, False
    else:
        layout = exhibit_layout(texts, previous["display"], last_label=previous["points"][-1]["label"],
                                table_grid=table_grid, second_label=previous["points"][1]["label"],
                                title=title, headline=previous["headline"], chart_labels=chart_labels)
        lines, below = list(layout.lines), layout.below
        single = compact_header(title, previous["headline"])
        if layout.two_below:
            limits, total = [7, 5, 5], 14
        elif below:
            limits, total = ([6, 6, 4], 13) if single else ([5, 5, 3], 11)
        elif len(texts) == 3:
            limits, total = ([6, 6, 6], 12) if single else ([5, 5, 5], 10)
        else:
            limits, total = [7, 7], 10
    editable = [i for i in range(len(texts)) if
                {"points", "page", f"point_{i + 1}"}.intersection(allowed)]
    reserved = sum(count for i, count in enumerate(lines) if i not in editable)
    budget = dict(previous_lines=lines, last_below_exhibit=below, max_lines_per_point=limits,
                  shared_lines_for_editable_points=total - reserved if editable else 0)
    if below and layout.two_below:
        budget["shared_limit"] = ("Only the first comment sits beside the table (up to seven lines). "
                                  "Points 2 and 3 span the page below and share seven more lines, "
                                  "with a minimum two-line reservation each.")
        budget["first_below_exhibit"] = 2
        remaining = 7 - sum(max(2, lines[i]) for i in (1, 2) if i not in editable)
        budget["shared_lines_for_editable_points"] = ((7 if 0 in editable else 0)
                                                      + (remaining if {1, 2}.intersection(editable) else 0))
    elif below:
        budget["first_two_combined_max_lines"] = (10 if lines[2] <= 3 else 9) if single else 8
        if single:
            budget["shared_limit"] = "Use up to 10+3 or 9+4 lines. The last comment spans the page."
    return budget


def overflow_feedback(page, layout, title, chart_labels):
    """Report actual line deficits and a feasible allocation without trimming the text."""
    sizes = [len(point.text) for point in page.points]
    prefix = f"The comments need {layout.lines} lines at 16pt ({sizes} characters in order). "
    if len(sizes) == 2:
        return prefix + "Two comments share 10 lines, maximum 7 per comment. Aim for 65–80 characters. "
    single = compact_header(title, page.headline)
    side, each = (12, 6) if single else (10, 5)
    message = prefix + f"Three side comments share {side} lines, at most {each} each. "
    if page.display == "chart" and chart_labels > 9:
        target = max(range(len(sizes)), key=lambda i: layout.lines[i])
        available = max(1, min(each, side - sum(layout.lines) + layout.lines[target]))
        chars = max(1, int(.92 * sizes[target] * available / layout.lines[target]))
        return (message + f"The {chart_labels} chart labels require a full-height chart. "
                f"There is no bottom row. If editable, shorten point {target+1} from "
                f"{sizes[target]} to about {chars} characters, retaining cited qualifications. ")
    last = page.points[-1]
    wide = body_lines(last.text, False, width=bottom_width_for(last.label))
    limit = 4 if single else 3
    combined = (10 if wide <= 3 else 9) if single else 8
    message += (f"Alternatively keep the first two at {combined} lines combined (now {sum(layout.lines[:2])}), "
                f"at most {each} each. Point 3 across the bottom needs {wide} lines, limit {limit}. ")
    if single:
        message += "With a fourth line in point 3 keep the first two within 9 combined. "
    if wide > limit:
        message += f"Shorten point 3 from {sizes[2]} to about {int(.92 * sizes[2] * limit / wide)} characters. "
    if sum(layout.lines[:2]) > combined:
        message += "Shorten points 1 or 2 if editable. "
    return message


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
