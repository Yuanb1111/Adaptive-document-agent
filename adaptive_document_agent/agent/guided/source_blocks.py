"""Detect distinct printed blocks without inventing dates for intervening activity."""
from collections import defaultdict
from functools import lru_cache
import re

from adaptive_document_agent.extraction.reporting_scope import literal_reporting_scope
from adaptive_document_agent.extraction.comparison_context import movement_subject
from adaptive_document_agent.services.calendar_claims import literal_calendar_dates

_FLOW = re.compile(r"(?i)^(?:for the )?(?:year|\w+ months) ended ")
_DATE_LINE = re.compile(r"(?i)^(?:(?:as )?(?:at|of|on) |(?:for the )?(?:year|\w+ months) ended )?"
                        r"(?:\d{1,2} [a-z]{3,9} |[a-z]{3,9} \d{1,2},? |(?:19|20)\d\d-)"
                        r"(?:\d{4}\b|\d\d-\d\d\b)")
_STATEMENT = re.compile(r"(?i)(?:(consolidated|standalone) statements? of [a-z &\-]{2,85}|"
                        r"statements? of [a-z &\-]{2,85} of (the company|the group))")


def statement_owner(line):
    if match := _STATEMENT.fullmatch(line):
        return (match[1] or match[2]).casefold()
    return ""


def _normal(text):
    """Keep decimal points, signs, units, labels and every printed digit."""
    return "".join(re.sub(r"(?:[.…]\s*){2,}", " ", text).split()).casefold()


def _sections(page, owner):
    day = ()
    flow = ""
    part = []
    for text in page.text.splitlines():
        line = " ".join(text.split())
        scope = statement_owner(line) or literal_reporting_scope(line)
        dates = literal_calendar_dates(line) if _DATE_LINE.match(line) else ()
        if scope or dates:
            if part:
                yield (day, owner), "".join(part)
            part = []
            if scope:
                owner, day = scope.casefold(), ()
                flow = ""
            if dates:
                if _FLOW.match(line):
                    flow = line.casefold()
                # A wrapped label such as "At [date], net of" is not the
                # standalone date heading elsewhere on the very same page.
                qualifier = line.casefold() if re.search(r"(?i)\b(of|in|from|for|to)$", line) else ""
                day = (tuple(sorted(dates)), qualifier, flow)
        part.append(_normal(line))
    if part:
        yield (day, owner), "".join(part)


def block_lookup(document, tables):
    """Find all possible blocks of the full printed row. Never select a convenient match."""
    pages = {p.page_number: p for p in document.pages}

    @lru_cache(maxsize=None)
    def sections(page, table_id):
        table = tables[table_id]
        # Only a physically continued table may carry a preceding scope
        # boundary. This evidence never supplies a missing entity or date.
        owner = ""
        if page > 1 and page - 1 in pages and any(row.page == page - 1 for row in table.rows):
            previous = list(_sections(pages[page - 1], ""))
            if previous:
                owner = previous[-1][0][1]
        return list(_sections(pages[page], owner)) if page in pages else []

    @lru_cache(maxsize=None)
    def lookup(page, table_id, index):
        cells = tables[table_id].rows[index].cells
        if not cells[0] or not any(cells[1:]):
            return set()
        signature = "".join(_normal(c or "") for c in cells)
        return {key for key, text in sections(page, table_id) if key[0] and signature in text}

    return lookup


def _row_label(line, row):
    """Verify the exact printed row, allowing a separately printed note suffix."""
    cells = row.cells
    if not cells or not cells[0]:
        return None
    label = _normal(cells[0])
    digits = "".join(_normal(s or "") for s in cells[1:])
    text = _normal(line)
    if not digits or not text.startswith(label) or not text.endswith(digits):
        return None
    shown = text[:-len(digits)]
    if re.fullmatch(re.escape(label) + r"(?:[（(]\d+[)）])?", shown):
        return shown
    return None


def _row_heading(table, row):
    """A heading in the retained grid must separate two complete rows."""
    if not table.raw_body_lines:
        return None
    found = []
    heading = ""
    for line in [*table.raw_header_lines[-1:], *table.raw_body_lines]:
        if name := _row_label(line, row):
            found.append((name, heading))
        elif (line.strip() and len(line) < 105 and re.search(r"[^\W\d_]", line)
              and not re.search(r"\d[)%]?$|[–—]$", line.strip())):
            heading = " ".join(line.split()).casefold()
    return found[0] if len(found) == 1 else None


def scope_lookup(pages):
    """Find scope boundaries, not facts. A boundary never supplies an entity in the output."""
    @lru_cache(maxsize=None)
    def scan(number):
        title = owner = block = topic = ""
        found = []
        for n in (number - 1, number):
            if n not in pages:
                continue
            block = ""
            topic = ""
            condition = ""
            lines = pages[n].text.splitlines()
            for pos, text in enumerate(lines):
                line = " ".join(text.split())
                if match := re.fullmatch(r"\s*(?:\d{1,3}(?:\.\s+|\s{2,})|\([A-Z]\)\s+)"
                                         r"([A-Z][A-Za-z, &/()\-]{2,110})", text.rstrip()):
                    title = " ".join(match[1].split()).casefold()
                    owner = block = topic = ""
                if re.search(r"(?i)\bassuming\b", line):
                    nearby = " ".join(" ".join(lines[pos:pos + 3]).split())
                    if assumption := re.search(r"(?i)\bassuming (?:that )?([^,.:;]{3,150})[,.:;]", nearby):
                        condition = assumption[1].casefold()
                if subject := movement_subject(line):
                    topic = subject.casefold()
                if scope := statement_owner(line) or literal_reporting_scope(line):
                    owner = scope.casefold()
                    block = ""
                elif re.fullmatch(r"[A-Z][A-Z &/()\-]{2,70}", line):
                    block = line.casefold()
                if n == number:
                    found.append((_normal(line), (title, owner, block, topic or title, condition)))
        return found

    def scope(item, row):
        if not row.cells or not row.cells[0]:
            return None
        signature = "".join(_normal(c or "") for c in row.cells)
        lines = scan(item.source_page)
        keys = {key for i, (line, key) in enumerate(lines) if line
                and "".join(s for s, _ in lines[max(0, i - 4):i + 1]).endswith(signature)}
        return next(iter(keys)) if len(keys) == 1 else None
    return scope


def _separated(items, keys):
    buckets = defaultdict(set)
    for item, key in zip(items, keys, strict=True):
        if not key:
            return False
        buckets[key].add(item.value)
    return len(buckets) > 1 and all(len(bucket) == 1 for bucket in buckets.values())


def _stub(table, index):
    """Only retained, printed, non-numeric stubs can separate repeated row blocks."""
    owner, day, parent = "", (), ""
    subheads = {s.strip()[:-1].casefold() for s in table.raw_body_lines if s.strip().endswith((':', '：'))}
    preceding = ""
    for row in table.rows[:index]:
        if not row.cells or not row.cells[0] or row.alignment_status != "resolved":
            continue
        text = " ".join(row.cells[0].split())
        if scope := literal_reporting_scope(text):
            owner = scope.casefold()
        if dates := literal_calendar_dates(text):
            day = tuple(sorted(dates))
        if (not any(row.cells[1:]) and re.fullmatch(r"[^\W\d_][\w /&\-]{1,80}", text)
                and not any(c.isdigit() for c in text)):
            if text.casefold() in subheads:
                if not parent:
                    parent = preceding
            else:
                parent = text.casefold()
        if any(row.cells[1:]):
            preceding = text.casefold()
    return owner, day, parent


def separate_context(items, tables, scope):
    """Do not transfer a heading to the row. Exclude both readings if scope is ambiguous."""
    sources = [tables[o.effective_table_id] for o in items]
    rows = [table.rows[o.row_id] for o, table in zip(items, sources, strict=True)]
    if len({t.table_id for t in sources}) == 1:
        stubs = [_stub(sources[0], o.row_id) for o in items]
        for i in (0, 1):
            if _separated(items, [s[i] for s in stubs]):
                return "different ownership or date headings within the printed stub"
        if (all(o.source_section for o in items)
                and _separated(items, [s[2] for s in stubs])):
            return "a repeated subheading under different printed parents"
        keys = [_row_heading(t, r) for t, r in zip(sources, rows, strict=True)]
        if _separated(items, keys):
            return "distinct printed subheadings or row qualifiers"
    if len({o.source_page for o in items}) > 1:
        keys = [scope(o, r) for o, r in zip(items, rows, strict=True)]
        if all(keys):
            # At least one complete heading tier must distinguish the groups.
            for indices in ((1,), (0,), (1, 2), (3,)):
                tiers = [tuple(k[i] for i in indices) for k in keys]
                if all(all(t) for t in tiers) and _separated(items, tiers):
                    return "distinct statement or numbered section headings"
            scoped_days = [(key[1], tuple(sorted(literal_calendar_dates(t.raw_header_lines[-1]))))
                           for t, key in zip(sources, keys, strict=True) if t.raw_header_lines]
            if (len(scoped_days) == len(keys) and all(all(pair) for pair in scoped_days)
                    and _separated(items, scoped_days)):
                return "different dated blocks under distinct reporting headings"
    if len({o.source_page for o in items}) == 1 and len({t.table_id for t in sources}) > 1:
        if all(not item.period for item in items):
            keys = [scope(o, r) for o, r in zip(items, rows, strict=True)]
            if all(keys) and _separated(items, [key[4] for key in keys]):
                return "different printed assumptions over undated grids"
        for table in sources:
            for other, row in zip(sources, rows, strict=True):
                if table is not other and any(_row_label(line, row) for line in table.raw_header_lines[:-1]):
                    return "a fragmented grid whose header contains another disputed data row"
    return None


def distinct_blocks(items, lookup):
    """Different values must have disjoint possible scope/date blocks."""
    values = defaultdict(set)
    for item in items:
        matches = lookup(item.source_page, item.effective_table_id, item.row_id)
        if not matches:
            return False
        for key in matches:
            values[key].add(item.value)
    return len(values) > 1 and all(len(bucket) == 1 for bucket in values.values())
