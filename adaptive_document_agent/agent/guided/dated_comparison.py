"""Verify a local assurance qualifier on one side of a dated balance comparison."""
import re

from adaptive_document_agent.services.calendar_claims import cited_chinese_days

from .reading import row_span, tokens


_SNAPSHOT = re.compile(r"(?<![\d.])(?:(?:19|20)\d{2}年)?(?:1[0-2]|0?[1-9])月(?:\d{1,2}日|底|末)")
_SHARED = re.compile(r"均|皆|全部|两(?:期|个时点)|各期|都[未已经]")
_DAY = re.compile(r"(?<![\d.])(?:19|20)\d{2}年(?:1[0-2]|0?[1-9])月\d{1,2}日")
_AMOUNT = re.compile(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")


def _listed(text, label, days):
    """An explicit respectively-list may qualify exactly one fully printed date."""
    first = _DAY.search(text)
    if not first or _SHARED.search(text) or tokens(text[:first.start()]):
        return
    parts = re.split(r"依次为|分别为", text[first.start():])
    if len(parts) != 2:
        return
    dates, amounts = (re.split(r"[、及和与]", part) for part in parts)
    if len(dates) < 2 or len(dates) != len(amounts) or not all(_AMOUNT.fullmatch(v) for v in amounts):
        return
    pairs = []
    for date, raw in zip(dates, amounts, strict=True):
        match = _DAY.match(date)
        if not match or date[match.end():] not in ("", f"（{label}）", f"({label})"):
            return
        resolved = cited_chinese_days(match[0], days)
        if len(resolved) != 1 or not resolved.issubset(days):
            return
        pairs.append((next(iter(resolved)), tokens(raw), label in date))
    if len({p[0] for p in pairs}) == len(pairs) and sum(p[2] for p in pairs) == 1:
        return pairs, amounts


def _parts(text, label, days):
    dates = list(_SNAPSHOT.finditer(text))
    if len(dates) != 2 or _SHARED.search(text) or tokens(text[:dates[0].start()]):
        return
    result = []
    for i, match in enumerate(dates):
        resolved = cited_chinese_days(match[0], days)
        if len(resolved) != 1 or None in resolved:
            return
        end = dates[i + 1].start() if i == 0 else len(text)
        fragment = text[match.end():end].strip("，, ")
        # A separately introduced remark is still checked by the ordinary
        # per-point literal checks. It cannot supply either balance.
        part = re.split(r"，(?=另|此外|同时还)", fragment, 1)[0]
        amounts = tokens(part)
        if len(amounts) != 1:
            return
        if label in part and re.search(r"\d", part.partition(label)[0]):
            if not re.search(r"[（(]\s*" + re.escape(label) + r"\s*[)）]", part):
                return
        result.append((next(iter(resolved)), amounts, label in part))
    if result[0][0] == result[1][0] or sum(r[2] for r in result) != 1:
        return
    if result[0][0][:4] != result[1][0][:4] and any("年" not in d[0] for d in dates):
        return
    return result


def comparison_matches(text, label, status, refs, reading, marker):
    """All amounts must share a complete printed row, with exactly one qualified date."""
    days = reading.column_dates(refs)
    ordered = _listed(text, label, days)
    pairs = ordered[0] if ordered else _parts(text, label, days)
    if not pairs:
        return False
    owners = set()
    for key, header in reading.headers.items():
        if not set(header.refs) <= refs or any(day not in header.dates.values() for day, _, _ in pairs):
            continue
        page = reading.pages[header.page]
        table = next(t for t in page.tables if t.table_id == key[1])
        if any(table.column_periods.count(day) != 1 for day, _, _ in pairs):
            continue
        columns = [table.column_periods.index(day) for day, _, _ in pairs]
        if ordered and (header.page in reading.unaligned
                        or columns != list(range(1, len(table.column_periods)))):
            continue
        target = next(col for col, pair in zip(columns, pairs, strict=True) if pair[2])
        if target >= len(table.column_audit_statuses):
            continue
        cited = [reading.passages[k] for k in refs if k in reading.by_page[header.page]]
        if not marker(status, " ".join(p.text for p in cited)):
            continue
        for index, row in enumerate(table.rows):
            if ordered and (row.alignment_status != "resolved" or list(row.cells[1:]) != ordered[1]):
                continue
            if (any(getattr(row, "column_periods", ()) or ())
                    or getattr(row, "page", None) not in (None, header.page)
                    or any(col >= len(row.cells) or tokens(row.cells[col] or "") != amounts
                           for col, (_, amounts, _) in zip(columns, pairs))):
                continue
            proof = row_span(row.cells, page.text)
            if not proof:
                continue
            start, end = proof
            covered = sum(max(0, min(p.end, end) - max(p.start, start)) for p in cited)
            if covered == end - start:
                owners.add((key, target, table.column_audit_statuses[target], index if ordered else None))
    return len(owners) == 1 and next(iter(owners))[2] == status
