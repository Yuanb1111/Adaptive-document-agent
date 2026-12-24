"""Tie a field's relative assurance statement to a single dated display cell."""
from datetime import date
import re

from adaptive_document_agent.services.noun_forms import regular_singular


_PREDICATE = re.compile(r"\s+(?:is|was)\s+(?P<status>(?:un)?audited)\b", re.I)
_RELATIVE = re.compile(r"(?:; the|, and its) latest (?:observation|balance|figure)", re.I)
_NAMED = re.compile(r"(?:the )?latest (?P<name>[a-z]+(?:[ -][a-z]+)*) (?:observation|balance|figure)", re.I)
_CLAUSE_END = re.compile(r"(?=$|[.;]($|\s)|, (?:and|but|so|yet) \w)", re.I)
_CELL = ("period", "raw", "unit", "scale", "currency")


def _name_matches(name, metric):
    """Keep the entire measure, permitting a regular attributive singular."""
    words = metric.casefold().split()
    if not words:
        return False
    tokens = name.casefold().replace("-", " ").split()
    if words[0] == "total" and len(words) > 1 and len(tokens) == len(words)-1:
        words = words[1:]
    return tokens[:-1] == words[:-1] and tokens[-1] in (words[-1], regular_singular(words[-1]))


def _same_history(rows, target):
    """A second label cannot introduce another set of observations.

    A named series may be displayed next to a shorter history from another
    table. Check every overlapping cell. Do not transfer a status between
    those sources, even if all their displayed amounts agree.
    """
    def identity(row):
        return tuple(row.get(k) for k in ("metric", "dimensions", "categories", "entity"))
    primary = {r["period"]: r for r in rows if identity(r) == identity(target)}
    seen = set()
    other = None
    for row in rows:
        period = row["period"]
        own = primary.get(period)
        if (not own or not row.get("raw") or row.get("entity") != target.get("entity")
                or row.get("categories") or any(row.get(k) != own.get(k) for k in _CELL)
                or row.get("assurance") != own.get("assurance")):
            return False
        key = (period, identity(row) == identity(target))
        if not key[1]:
            if other is not None and other != identity(row):
                return False
            other = identity(row)
        if key in seen:
            return False
        seen.add(key)
    return True


def _component_matches(owner, row):
    proof = owner.table_component
    if not proof or owner.mention.text != proof.item_name or proof.item.page not in row["pages"]:
        return False
    if row.get("categories") != {"category": proof.item_name}:
        return False
    return sum(all(getattr(cell, k) == row.get(k) for k in _CELL) for cell in proof.cells) == 1


def _predicate(text, owner, row, single):
    anchor = owner.mention
    if anchor.start != 0 or anchor.link not in ("name", "paraphrase"):
        return
    label = _NAMED.fullmatch(anchor.text)
    if label and single and not row.get("categories") and _name_matches(label["name"], row["metric"]):
        return _PREDICATE.match(text, anchor.end)
    # A trailing reference needs its own exact named antecedent in this
    # statement. A category also needs the declared, verified table cell.
    if row.get("categories"):
        if not single or not _component_matches(owner, row):
            return
    elif anchor.text.casefold() != row["metric"].casefold():
        return
    tail = list(_RELATIVE.finditer(text, anchor.end))
    if len(tail) != 1 or re.search(r"[.!?。！？\n]", text[anchor.end:tail[0].start()]):
        return
    return _PREDICATE.match(text, tail[0].end())


def latest_statement(fields, narrative, rows, single):
    """Return only the verified predicate span. Keep the original dated caption."""
    if (not narrative or not narrative.statements or not rows
            or any(not r.get("pages") or not r.get("period") for r in rows)):
        return
    text = fields.get("qualification", "")
    if not _PREDICATE.search(text) or narrative.text != fields.get("judgment", "") + " " + text:
        return
    # Recheck text, role, mention offsets and passage coordinates.
    sections = list(narrative.sections(narrative.text))
    if len(sections) != 2 or sections[1][1] != text:
        return
    owner = sections[1][2]
    if not all(re.fullmatch(r"\d{4}-\d\d-\d\d", row["period"]) for row in rows):
        return
    try:
        latest = max(date.fromisoformat(row["period"]) for row in rows)
    except ValueError:
        return
    candidates = [r for r in rows if r["period"] == latest.isoformat()]
    if len(candidates) != 1:
        return
    row, = candidates
    if len(row["pages"]) != 1 or not row.get("raw") or (not single and not _same_history(rows, row)):
        return
    match = _predicate(text, owner, row, single)
    if not match or not _CLAUSE_END.match(text, match.end()):
        return
    status = match["status"].casefold()
    if (row.get("assurance") != status or not owner.subject.casefold().startswith(status + " ")
            or re.findall(r"\b(?:un)?audited\b", owner.subject.casefold()) != [status]):
        return
    # If the semantic subject names a month, it must be the displayed month.
    if re.search(r"\d", owner.subject):
        month = latest.strftime("%B %Y")
        if (not re.search(r"\b" + month + r"\b", owner.subject, re.I)
                or re.findall(r"\d+", owner.subject) != [str(latest.year)]):
            return
    elif not owner.table_component:
        return
    markers = [(ref, line.strip().casefold()) for ref in owner.evidence if ref.page in row["pages"]
               for line in ref.text.splitlines() if line.strip().casefold() in ("(audited)", "(unaudited)")]
    if len(markers) != 1 or markers[0][1] != f"({status})":
        return
    marker = markers[0][0]
    start, end = match.span()
    return dict(field="qualification", kind="latest_assurance", period=row["period"],
                literal=text[start:end], start=start, end=end, pages=list(row["pages"]),
                subject=owner.mention.text, metric=row["metric"], raw=row["raw"],
                marker=dict(page=marker.page, start=marker.start, end=marker.end, text=marker.text))
