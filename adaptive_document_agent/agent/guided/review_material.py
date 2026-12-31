"""Factor only repeated data out of the reviewer payload, never out of the signed submission."""
from .reading import encoded


_HEADER = ("page", "table", "unit", "periods", "assurance", "header_references", "printed_header",
           "header_span", "period_ends", "audit_alignment")


def marked_columns(document):
    """Put printed markers beside the corresponding visible headers for independent checks."""
    rows = document.get("exhibits", [])
    grid = document.get("visible", {}).get("grid")
    if not rows or not grid:
        return []
    original = rows[0]
    axis = original.get("audit_alignment")
    periods = original.get("periods", [])
    shown = grid.get("periods", [])
    if (not isinstance(axis, dict) or len(periods) != len(shown) or len(set(periods)) != len(periods)
            or not axis.get("printed_markers")
            or any(row.get("periods") != periods or row.get("audit_alignment") != axis for row in rows)):
        return []
    centers = axis.get("period_center_x_pt", {})
    if not all(period in centers for period in periods):
        return []
    return [dict(period=period, visible=label, year_x=centers[period],
                 printed=[(m["text"], m["center_x_pt"]) for m in axis["printed_markers"] if m["period"] == period])
            for period, label in zip(periods, shown, strict=True)]


def review_copy(document):
    """Keep the visible page verbatim and link its ordered claims to their own original passages."""
    if "proposal" not in document:
        return document
    page, visible = document["proposal"], document["visible"]
    for field in ("display", "headline"):
        if page[field] != visible[field]:
            raise ValueError("Displayed page differs from the submitted proposal")
    points = []
    for point, copy in zip(page["points"], visible["points"], strict=True):
        both = copy["text"] + ("\n"+copy["speaker_detail"] if copy.get("speaker_detail") else "")
        if point["label"] != copy["label"] or point["text"] != both:
            raise ValueError("Displayed comment differs from the submitted proposal")
        points.append({k: v for k, v in point.items() if k not in ("label", "text")})
    proposal = {k: v for k, v in page.items() if k not in ("display", "headline", "points")}
    packet = dict(document, proposal=dict(**proposal, points=points))
    rows = document["exhibits"]
    if len(rows) > 1:
        shared = {k: rows[0][k] for k in _HEADER if k in rows[0] and
                  all(k in row and encoded(row[k]) == encoded(rows[0][k]) for row in rows[1:])}
        if shared:
            packet["exhibit_header"] = shared
            packet["exhibits"] = [{k: v for k, v in row.items() if k not in shared} for row in rows]
    return packet
