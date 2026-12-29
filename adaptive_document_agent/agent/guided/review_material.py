"""Factor only repeated data out of the reviewer payload, never out of the signed submission."""
from .reading import encoded


_HEADER = ("page", "table", "unit", "periods", "assurance", "header_references", "printed_header",
           "header_span", "period_ends", "audit_alignment")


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
        if any(point[field] != copy[field] for field in ("label", "text")):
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
