"""Locate exposed table rows in a second, independent reading of the original PDF.

No fuzzy numeric matching, dropped signs or inferred periods. An ambiguous row
is explicitly left for visual review. Never modifies agent observations.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import re

from adaptive_document_agent.services.decision_evidence import checked_edition

_LEADER = re.compile(r"(?:\(cid:\d+\)|[·…•]|\.{2,})")
_SPACE = re.compile(r"\s+")


def _label(text):
    return _SPACE.sub("", _LEADER.sub("", text)).casefold()


def _lines(page):
    raw = page.extract_words(x_tolerance=1.5, y_tolerance=2)
    lines = []
    for word in sorted(raw, key=lambda w:(w["bottom"],w["x0"])):
        if not lines or abs(lines[-1][0]["bottom"] - word["bottom"]) > 2:
            lines.append([])
        lines[-1].append(word)
    return [sorted(line, key=lambda w:w["x0"]) for line in lines]


def match_row(lines, label, cells):
    """A hit needs the full ordered suffix and its adjacent row label. Keep duplicates ambiguous."""
    if not _label(label) or not cells or not all(cells):
        return []
    found = []
    for i, line in enumerate(lines):
        if len(line) < len(cells):
            continue
        suffix = line[-len(cells):]
        if [word["text"] for word in suffix] != cells:
            continue
        prefix = [w["text"] for w in line[:-len(cells)]]
        for j in range(i, max(i-5, -1), -1):
            if j < i:
                prefix = [w["text"] for w in lines[j]] + prefix
            if _label(" ".join(prefix)) == _label(label):
                found.append([[round(w[k], 2) for k in ("x0","top","x1","bottom")] for w in suffix])
                break
    return found


def inspect_rows(raw, result):
    import pdfplumber
    from io import BytesIO

    if result.document.sha256 != sha256(raw).hexdigest():
        raise ValueError("Financial audit requires the original PDF")
    draft, rows = checked_edition(result)
    pages = defaultdict(dict)
    for exhibit in draft.exhibits:
        for m in exhibit.measures:
            series = rows[m.series]
            for obs in series.observations:
                row = series.table.rows[obs.row_id]
                key = f"{obs.table_id}/{obs.row_id}"
                entry = pages[row.page].setdefault(key,dict(page=row.page, label=row.cells[0],
                    cells=row.cells[1:], displayed={}, headers=series.table.headers))
                entry["displayed"][obs.column_id] = dict(value=obs.raw_value, period=obs.period,
                    unit=series.unit, assurance=obs.audited_status)
    checks = {}
    with pdfplumber.open(BytesIO(raw), pages=sorted(pages)) as pdf:
        for page in pdf.pages:
            lines = _lines(page)
            for key, record in pages[page.page_number].items():
                matches = match_row(lines,record["label"] or "",record["cells"])
                checks[key] = dict(record, hits=len(matches),
                                   matched_cells=(matches[0] if len(matches)==1 else []))
    if len(checks) != sum(map(len, pages.values())):
        raise ValueError("A financial evidence page was missing on reinspection")
    matched = sum(len(c["displayed"]) for c in checks.values() if c["hits"] == 1)
    return dict(physical_pages=sorted(pages), checks=checks, uniquely_located=matched,
                total=sum(len(c["displayed"]) for c in checks.values()),
                manual_review=[key for key,c in checks.items() if c["hits"] != 1],
                scope="Literal table rows only. Dates, scope and assurance require separate review.")
