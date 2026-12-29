"""Supply source positions and keep a rejected finding's corrections in scope."""
import json
import re


_ADDRESS = re.compile(r'(?<![\w.])P([1-9]\d*)\.[1-9]\d*(?!\w|\.\d)')


def related_passages(entries, passages, checks):
    """Resolve cross-checks named in prior rejections, never a writer's claims.

    A reviewer can point to another checked passage but cannot supply the
    source text. A later rejection must not invalidate a locked sibling's links.
    """
    checked = {p for check in checks.values() for p in check.pages}
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get('review'), dict):
            continue
        verdicts = entry['review'].get('verdicts')
        if not isinstance(verdicts, list):
            continue
        for verdict in verdicts:
            if not isinstance(verdict, dict) or verdict.get('accepted') is not False:
                continue
            sid, note = verdict.get('section_id'), verdict.get('reason')
            if not isinstance(sid, str) or sid not in checks or not isinstance(note, str):
                continue
            for match in _ADDRESS.finditer(note):
                key = match.group()
                row = passages.get(key)
                if (row and str(row['page']) == match[1] and row['page'] in checked
                        and row['page'] not in checks[sid].pages):
                    result.setdefault(sid, {})[key] = dict(page=row['page'], text=row['text'])
    return result


def original_header_grid(table, source):
    """Verify the ordered header tiers against the whitespace-normalized PDF page."""
    if getattr(table, "source_layout_status", "") != "checked":
        return None
    rows = table.raw_header_cells
    if (len(rows) < 2 or len(rows) != len(table.raw_header_lines)
            or any(len(row) != len(rows[0]) for row in rows)):
        return None
    printed = [" ".join(line.split()) for line in table.raw_header_lines]
    if (not all(printed) or " ".join(printed) not in source
            or any("".join(line.split()) != "".join("".join(row).split())
                   for row, line in zip(rows, printed))):
        return None
    return rows


def checked_headers(result, pages, *, character_limit):
    """Preserve empty cells so a single qualifier cannot drift across periods.

    A position map is optional. Never shorten the primary source text to fit it
    or offer reconstructed labels in place of the printed rows.
    """
    headers = []
    for page in result.document.pages:
        if page.page_number not in pages:
            continue
        source = " ".join(page.text.split())
        for table in page.tables:
            rows = original_header_grid(table, source)
            if not rows:
                continue
            grid = dict(page=page.page_number, rows=rows, spans=table.raw_header_spans)
            size = len(json.dumps(grid, ensure_ascii=False)) + 2
            if size <= character_limit:
                headers.append(grid)
                character_limit -= size
    return headers


def earlier_objections(entries, pending, feedback):
    """Prior verdicts guide edits only. Never treat them as evidence or approval."""
    history = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        review = entry.get("review")
        if not isinstance(review, dict) or not isinstance(review.get("verdicts"), list):
            continue
        for verdict in review["verdicts"]:
            if not isinstance(verdict, dict) or verdict.get("accepted") is not False:
                continue
            sid, note = verdict.get("section_id"), verdict.get("reason")
            if (isinstance(sid, str) and sid in pending and isinstance(note, str)
                    and 0 < len(note) <= 2400 and note != feedback.get(sid)):
                prior = history.setdefault(sid, [])
                if note not in prior:
                    prior.append(note)
    return {sid: notes[-3:] for sid, notes in history.items()}


def correction_context(context, passages, pending, checks, *, related=None):
    """Include disputed pages and separately marked reviewer-nominated passages.

    Keep the original brief for cross-checking. The separate reviewer receives
    all sections and the full appendix after the deterministic evidence gates.
    """
    pages = {p for sid in pending for p in checks[sid].pages}
    scoped = dict(context)
    scoped["checks"] = [c for c in context["checks"] if c["section_id"] in pending]
    scoped["source_pages"] = {key: row["text"] for key, row in passages.items() if row["page"] in pages}
    scoped["complete_physical_pdf_pages"] = sorted(pages)
    links = {sid: rows for sid, rows in (related or {}).items() if sid in pending}
    if links:
        scoped['related_source_passages'] = links
    if "header_positions" in context:
        scoped["header_positions"] = [h for h in context["header_positions"] if h["page"] in pages]
    return scoped
