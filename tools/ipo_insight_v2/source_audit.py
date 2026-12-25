"""Locate exposed table rows in a second, independent reading of the original PDF.

No fuzzy numeric matching, dropped signs or inferred periods. An ambiguous row
is explicitly left for visual review. Never modifies agent observations.
"""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import re

from adaptive_document_agent.services.decision_evidence import checked_edition
from .source_units import needs_percent_proof, shared_percent_header

_LEADER = re.compile(r"(?:\(cid:\d+\)|[·…•]|\.{2,})")
_SPACE = re.compile(r"\s+")


def _label(text):
    return _SPACE.sub("", _LEADER.sub("", text)).casefold()


def _lines(page):
    raw = page.extract_words(x_tolerance=1.5, y_tolerance=2, return_chars=True)
    lines = []
    for word in sorted(raw, key=lambda w:(w["bottom"],w["x0"])):
        if not lines or abs(lines[-1][0]["bottom"] - word["bottom"]) > 2:
            lines.append([])
        lines[-1].append(word)
    return [sorted(line, key=lambda w:w["x0"]) for line in lines]


def _raised_marker(words):
    """Recognize a terminal note marker only from smaller, raised PDF glyphs."""
    glyphs = [c for word in words for c in word.get("chars", ())
              if not _LEADER.fullmatch(c["text"]) and c["text"].strip()]
    text = "".join(c["text"] for c in glyphs)
    match = re.search(r"\([0-9]{1,3}\)$", text)
    if not match or len(text) != len(glyphs) or not match.start():
        return None
    base = glyphs[match.start()-1]
    if (base["size"] > 0 and all(0 < c["size"] < 0.85 * base["size"]
            and c["bottom"] < base["bottom"] - 0.2 * base["size"] for c in glyphs[match.start():])):
        return match[0]
    return None


def match_row(lines, label, cells, *, source_labels=None):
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
        prefix = line[:-len(cells)]
        for j in range(i, max(i-5, -1), -1):
            if j < i:
                prefix = lines[j] + prefix
            raw = " ".join(w["text"] for w in prefix)
            printed, expected = _label(raw), _label(label)
            marker = _raised_marker(prefix) if printed.startswith(expected + "(") else None
            if printed == expected or (marker and printed == expected + marker):
                if source_labels is not None:
                    source_labels.append(dict(printed=raw, raised_marker=marker))
                found.append([[round(w[k], 2) for k in ("x0","top","x1","bottom")] for w in suffix])
                break
    return found


def _leader_line(line):
    # Some PDF fonts put the dotted fill between a row name and its value
    # on a separate baseline. A single unknown glyph is never a leader.
    return (len(line) >= 3 and len({w["text"] for w in line}) == 1
            and re.fullmatch(r"(?:\(cid:\d+\)|[.·…•])",line[0]["text"])
            and all(a["x1"] <= b["x0"] for a,b in zip(line,line[1:])))


def match_literal(lines, page_text, proof):
    """Match an exact bound span with both neighbours, never a naked substring of a number."""
    start, end = proof["start"], proof["end"]
    if (not 0 <= start < end <= len(page_text) or not proof["raw"].strip()
            or page_text[start:end] != proof["raw"]):
        raise ValueError("A narrative reference lost its original literal or offset")
    before = _SPACE.sub("", page_text[:start])
    after = _SPACE.sub("", page_text[end:])
    left,right = before[-18:],after[:18]
    literal = _SPACE.sub("", proof["raw"])
    # Track the word containing each character. The PDF reader can split a
    # currency sign, date or scaled quantity across words or physical lines.
    indexes, pieces, words, boundaries = [], [], [], []
    for line in lines:
        if _leader_line(line):
            boundaries.append(len(indexes))
            continue
        for word in line:
            token = _SPACE.sub("", word["text"])
            indexes.extend([len(words)] * len(token))
            words.append(word)
            pieces.append(token)
    text = "".join(pieces)
    query = left + literal + right
    positions = []
    offset = text.find(query)
    while offset >= 0:
        pos = offset + len(left)
        end_pos = pos + len(literal)
        if ((left or pos == 0) and (right or end_pos == len(text))
                and not any(pos < gap < end_pos for gap in boundaries)):
            positions.append(pos)
        offset = text.find(query, offset+1)
    # Repeated date headings can have identical nearby text. Only accept a
    # longer two-sided exact context if it is unique in BOTH extractions.
    # Never resolve a tie using the order or closeness of a page boundary.
    if len(positions)>1:
        original = before+literal+after
        for radius in (36,72,144,288):
            if (min(len(before),len(after))<radius or any(
                    p<radius or p+len(literal)+radius>len(text) for p in positions)):
                break
            context = before[-radius:]+literal+after[:radius]
            if original.find(context)!=original.rfind(context):
                continue
            hits = [p for p in positions if text[p-radius:p+len(literal)+radius]==context]
            if len(hits)==1 and text.find(context)==text.rfind(context):
                positions = hits
                break
    matches = []
    for pos in positions:
        match = words[indexes[pos]:indexes[pos+len(literal)-1]+1]
        matches.append([[round(w[k], 2) for k in ("x0","top","x1","bottom")] for w in match])
    return matches


def _narrative_match(proof, lines, page_text, tables):
    if "observation" in proof:
        table = tables[proof["table"]]
        row = table.rows[proof["row"]]
        column = proof["column"]
        if (row.page != proof["page"] or not 0 < column < len(row.cells)
                or row.cells[column] != proof["raw"] or table.column_periods[column] != proof["period"]):
            raise ValueError("A narrative cell lost its row, period or original value")
        return [[hit[column-1]] for hit in match_row(lines, row.cells[0], row.cells[1:])]
    if "start" in proof and "end" in proof:
        return match_literal(lines, page_text, proof)
    # Legacy coordinate-only witnesses require review on the page.
    return []


def require_source_matches(audit, trace):
    """Do not fund the next review while the original PDF still has unresolved witnesses."""
    for item in audit.get("shared_percentage_headers",{}).values():
        proof = item["proof"]
        if not proof or not set(item["displayed"]) <= set(proof["observation_ids"]):
            raise ValueError("Unresolved shared percentage unit on an original PDF table")
    for section, count, label in (
        (audit, trace["verified_series_cells"], "financial series"),
        (audit["narrative"], trace["narrative_numeric_bindings"], "numeric citations"),
    ):
        if section["total"] != count:
            raise ValueError(f"The independent source audit omitted displayed {label}")
        if section["manual_review"] or section["uniquely_located"] != count:
            raise ValueError(f"Unresolved original PDF matches for {label}. Inspect the financial rows report.")


def inspect_rows(raw, result):
    import pdfplumber
    from io import BytesIO

    if result.document.sha256 != sha256(raw).hexdigest():
        raise ValueError("Financial audit requires the original PDF")
    draft, rows = checked_edition(result)
    pages = defaultdict(dict)
    narrative = defaultdict(dict)
    texts = {p.page_number: " ".join(p.text.split()) for p in result.document.pages}
    tables = {t.table_id: t for p in result.document.pages for t in p.tables}
    percentages = {}
    def verify_unit(table, page, column, observation):
        if needs_percent_proof(table, column):
            detail = percentages.setdefault(table.table_id, dict(page=page, displayed=[], proof=None))
            if detail["page"] != page:
                raise ValueError("A shared percentage header must be on the same physical page")
            detail["displayed"].append(observation)
    for position, binding in result.decision_edition["numeric_bindings"].items():
        for index, proof in enumerate(binding["cells"], 1):
            narrative[proof["page"]][f"{position}.{index}"] = proof
            if proof.get("kind") == "percent" and "observation" in proof:
                verify_unit(tables[proof["table"]],proof["page"],proof["column"],proof["observation"])
    for exhibit in draft.exhibits:
        for m in exhibit.measures:
            series = rows[m.series]
            for obs in series.observations:
                row = series.table.rows[obs.row_id]
                if obs.unit == "percent":
                    verify_unit(series.table,row.page,obs.column_id,obs.id)
                key = f"{obs.table_id}/{obs.row_id}"
                entry = pages[row.page].setdefault(key,dict(page=row.page, label=row.cells[0],
                    cells=row.cells[1:], displayed={}, headers=series.table.headers))
                # JSON object keys are strings. Normalize before hashing so
                # columns 2 and 10 keep the same order on a second reading.
                entry["displayed"][str(obs.column_id)] = dict(value=obs.raw_value, period=obs.period,
                    unit=series.unit, assurance=obs.audited_status)
    checks, literals = {}, {}
    required = sorted(set(pages) | set(narrative))
    with pdfplumber.open(BytesIO(raw), pages=required) as pdf:
        for page in pdf.pages:
            lines = _lines(page)
            for table_id, item in percentages.items():
                if page.page_number == item["page"]:
                    observations = [o for o in result.observations if o.table_id == table_id]
                    item["proof"] = shared_percent_header(tables[table_id], observations, lines, match_row)
            for key, record in pages.get(page.page_number, {}).items():
                labels = []
                matches = match_row(lines,record["label"] or "",record["cells"],source_labels=labels)
                checks[key] = dict(record, hits=len(matches), source_labels=labels,
                                   matched_cells=(matches[0] if len(matches)==1 else []))
            for key, proof in narrative.get(page.page_number, {}).items():
                matches = _narrative_match(proof, lines, texts[page.page_number], tables)
                literals[key] = dict(proof=proof, hits=len(matches),
                                     matched_words=(matches[0] if len(matches)==1 else []))
    if (len(checks) != sum(map(len, pages.values()))
            or len(literals) != sum(map(len, narrative.values()))):
        raise ValueError("A financial evidence page was missing on reinspection")
    matched = sum(len(c["displayed"]) for c in checks.values() if c["hits"] == 1)
    return dict(physical_pages=required, checks=checks, uniquely_located=matched,
                shared_percentage_headers=percentages,
                total=sum(len(c["displayed"]) for c in checks.values()),
                manual_review=[key for key,c in checks.items() if c["hits"] != 1],
                narrative=dict(checks=literals, total=len(literals),
                    uniquely_located=sum(c["hits"] == 1 for c in literals.values()),
                    manual_review=[key for key,c in literals.items() if c["hits"] != 1]),
                scope="Literal table rows and bound narrative figures. Scope and assurance need separate review.")
