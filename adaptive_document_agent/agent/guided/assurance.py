"""Keep a prose assurance qualifier attached to its own dated, cited table column."""
import re

from adaptive_document_agent.services.calendar_claims import cited_chinese_days, mask_translated_dates

from .reading import tokens
from .dated_comparison import comparison_matches
from .flow_assurance import flow_matches
from .inline_assurance import inline_matches

_STATUS = re.compile(r"(?:未[经經]?|已[经經]?|[经經])(?:审计|審計|审阅|審閱|审核|審核)|\b(?:un)?audited\b", re.I)
_HALF = re.compile(r"(?<!\d)(?P<year>(?:19|20)\d{2})年上半年[（(]?(?P<status>未[经經]?审计|已[经經]?审计)[）)]?")
_HELP = ("Use the exhibit's own audit status markers. For the same flow comparison REMOVE audit claims "
         "from the headline, points and labels. The exhibit already prints the correct status of "
         "each column. Retain dates, results and explanations. Unknown is not unaudited. "
         "For a separate narrative respectively-list with an inline status, keep the entire group "
         "of like periods, full dates, exact currency-prefixed amounts and parenthesis on that amount. "
         "For a separate cited flow table, use the entire ordered row or one complete duration group "
         "with full dates and durations, original amounts, units, signs and accounting parentheses "
         "even for a loss. Qualify only the physically marked amount. Cite every passage from "
         "header through that row. Never extend a column marker to another column. For a "
         "separate dated balance use a sentence with just its own full date, amount and matching "
         "assurance. Cite the header, original marker and data row.")


def _marker(status, proof):
    pattern = (r"\bunaudited\b|未[经經]?[审審][计計核]" if status == "unaudited"
               else r"\baudited\b|已[经經]?[审審][计計核]")
    return re.search(pattern, proof, re.I)


def _half_year(text, status, refs, reading, selected):
    """Bind a parenthetical qualifier to its own interim figure, even in a comparison."""
    part, *rest = re.split(r"，|,(?!\d)", text)
    match = _HALF.search(part)
    if (not match or tokens(part[:match.start()]) or re.search(r"均|皆|全部|两期|各期", part)
            or rest and not re.match(r"\s*(?:19|20)\d{2}年", rest[0])):
        return False
    amounts = tokens(part[match.end():])
    if not amounts:
        return False
    year = match["year"]
    supported = set()
    for series in selected:
        trace = reading.exhibit_trace(series)
        if (not trace.get("header_references") or not trace.get("row_references")
                or not set(trace["header_references"] + trace["row_references"]) <= refs):
            continue
        proof = " ".join(t for k, t in reading.by_page[series.page].items() if k in refs)
        if not _marker(status, proof):
            continue
        for cell, end in zip(series.cells, trace.get("period_ends", ())):
            if (cell.period.replace(" ", "") == "6M" + year and end == year + "-06-30"
                    and cell.audited_status == status and cell.raw_value in proof):
                supported.update(tokens(cell.raw_value))
    return amounts <= supported


def _matches(text, status, refs, reading):
    days = cited_chinese_days(text, reading.column_dates(refs))
    if len(days) != 1 or None in days:
        return False
    day, = days
    printed = tokens(mask_translated_dates(text, [], column_dates=days))
    owners, supported = set(), set()
    for key, header in reading.headers.items():
        if day not in header.dates.values() or not set(header.refs) <= refs:
            continue
        table = next(t for t in reading.pages[header.page].tables if t.table_id == key[1])
        proof = " ".join(t for k, t in reading.by_page[header.page].items() if k in refs)
        if not _marker(status, proof):
            continue
        for i, period in enumerate(table.column_periods):
            if period != day or header.dates.get(period) != day or i >= len(table.column_audit_statuses):
                continue
            for row in table.rows:
                if i >= len(row.cells):
                    continue
                value = (row.cells[i] or "").strip()
                if value and (printed & tokens(value)) and value in proof:
                    owners.add(table.column_audit_statuses[i])
                    supported.update(tokens(value))
    return owners == {status} and printed <= supported


def check_assurance(page, reading, selected=()):
    for _, message in assurance_errors(page, reading, selected):
        raise ValueError(message)


def assurance_errors(page, reading, selected=()):
    """Locate all invalid markers before a writer chooses the editable fields."""
    if not page.rows:
        return
    help_text = _HELP
    if selected:
        help_text += " Selected columns: " + ", ".join(
            f"{c.period}={c.audited_status}" for c in selected[0].cells)
    if _STATUS.search(page.headline):
        yield None, help_text
    for i, point in enumerate(page.points, 1):
        if _STATUS.search(point.label):
            yield i, f"Point {i} label: {help_text}"
        clauses = re.split(r"([。；;\n])", point.text)
        flow = None
        for j, clause in enumerate(clauses[::2], 1):
            previous = flow if j > 1 and clauses[j*2-3] in ("；", ";") else None
            flow = None
            labels = _STATUS.findall(clause)
            if not labels:
                continue
            status = "unaudited" if labels[0].lower().startswith(("未", "un")) else "audited"
            refs = set(point.references)
            if len(labels) == 1 and not re.search(r"审阅|審閱", labels[0]):
                if _HALF.search(clause):
                    if _half_year(clause, status, refs, reading, selected):
                        continue
                elif (flow := flow_matches(clause, labels[0], status, refs, reading, previous)):
                    continue
                elif (inline_matches(clause, labels[0], status, refs, reading)
                      or comparison_matches(clause, labels[0], status, refs, reading, _marker)
                      or _matches(clause, status, refs, reading)):
                    continue
            yield i, (f"Point {i}, clause {j}, '{labels[0]}': {help_text} "
                      "For an update to a balance, isolate the supported balance with its exact "
                      "date in a sentence ending in 。 or ；. Put other dates outside that sentence. "
                      "For flows keep the verified period group and use the signed row as printed.")
