"""Bind a marker in an authored list to an entire separately cited flow row."""
from dataclasses import dataclass
from itertools import groupby
import re

from .column_evidence import column_alignment
from .reading import row_span

_CN = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一")
_FLOW = re.compile(r"(FY|[1-9]M|1[01]M)\s?((?:19|20)\d{2})")
_CURRENCIES = {"CNY": ("人民币", "元"), "RMB": ("人民币", "元"), "USD": ("", "美元"),
               "HKD": ("", "港元"), "GBP": ("", "英镑"), "EUR": ("", "欧元")}
_SCALES = {1: "", 1000: "千", 1_000_000: "百万", 1_000_000_000: "十亿"}
_SUBJECT = r"[^0-9，,。；;（）()、]{1,85}"
_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_SIGNED = re.compile(rf"(?:-?{_NUMBER}|\({_NUMBER}\))")


@dataclass(frozen=True)
class OrderedFlow:
    table: tuple[int, str]
    columns: tuple[int, ...]
    spans: tuple[tuple[int, int], ...]


def _duration(periods, dates, marked=None, label=""):
    """Build the only date groups permitted by the complete, ordered original header."""
    groups = []
    for kind, series in groupby(periods, key=lambda p: _FLOW.fullmatch(p)[1]):
        keys = list(series)
        ends = [dates[p] for p in keys]
        if any(end[:4] != key[-4:] for key, end in zip(keys, ends)):
            return
        same_end = len({day[4:] for day in ends}) == 1
        days = []
        for index, end in enumerate(ends):
            when = f"{int(end[5:7])}月{int(end[8:])}日"
            if same_end and index < len(ends)-1:
                when = f"(?:{when})?"
            days.append(end[:4] + "年" + when)
        if kind == "FY":
            n = len(keys)
            count = "两" if n == 2 else _CN[n]
            duration = rf"(?:{count}个)?(?:财年|年度)"
        else:
            duration = _CN[int(kind[:-1])] + "个月"
        if marked in keys:
            parts = []
            for key, end in zip(keys, ends, strict=True):
                date = f"{end[:4]}年{int(end[5:7])}月{int(end[8:])}日"
                part = "截至" + date + "止" + (r"(?:财年|年度)" if kind == "FY" else duration)
                parts.append(part + ("（" + label + "）" if marked == key else ""))
            groups.append("[、及与和]".join(parts))
        else:
            groups.append("截至" + "[、及与和]".join(days) + "止" + duration)
    return r"(?:，?(?:以及|及|和)|，)".join(groups)


def _row_match(table, row, columns, label, marked, wording):
    """A single shared unit is legal only for the same currency and scale throughout."""
    currency, scale = table.default_currency, table.default_unit_scale
    if currency not in _CURRENCIES or scale not in _SCALES:
        return False
    prefix, suffix = _CURRENCIES[currency]
    suffix = _SCALES[scale] + suffix
    cells, numbers = [], []
    for i in columns:
        raw = row.cells[i]
        if (currency != table.column_currencies[i] or scale != table.column_scales[i]
                or not _SIGNED.fullmatch(raw or "")):
            return False
        literal = re.escape(raw)
        if raw.startswith("("):
            literal = "(?:" + literal + "|（" + re.escape(raw[1:-1]) + "）)"
        numbers.append(literal)
        cell = prefix + literal + suffix
        if i == marked:
            cell += "（" + label + "）"
        cells.append(cell)
    if re.fullmatch("[、及与和]".join(cells), wording):
        return True
    return marked is None and re.fullmatch(prefix + "[、及与和]".join(numbers) + suffix, wording) is not None


def _axes(table, header):
    """Only actual amounts make up a duration group. Note references stay in row evidence."""
    n = len(table.column_periods)
    fields = ("column_types", "column_audit_statuses", "column_scales", "column_currencies")
    if (not 3 <= n <= 12 or table.column_periods[0]
            or any(len(getattr(table, field, None) or ()) != n for field in fields)):
        return
    cols = []
    for i in range(1, n):
        period = table.column_periods[i]
        if (table.column_types[i] == "reference" and not period and not table.column_currencies[i]
                and not table.column_scales[i] and table.column_audit_statuses[i] == "unknown"):
            continue
        if (table.column_types[i] != "amount" or not _FLOW.fullmatch(period or "")
                or not header.dates.get(period)):
            return
        cols.append(i)
    if not 2 <= len(cols) <= 10 or len({table.column_periods[i] for i in cols}) != len(cols):
        return
    yield tuple(cols)
    groups = {}
    for i in cols:
        kind = _FLOW.fullmatch(table.column_periods[i])[1]
        groups.setdefault(kind, []).append(i)
    if len(groups) > 1:
        for indices in groups.values():
            if len(indices) >= 2 and indices[-1]-indices[0]+1 == len(indices):
                yield tuple(indices)


def flow_matches(clause, label, status, refs, reading, previous=None):
    """A second row may follow a semicolon only on the same independently checked columns."""
    continuation = "截至" not in clause
    if (not re.search("依次为|分别为", clause) or (continuation and not previous)
            or re.search(r"均|皆|全部|两期|各期|各年|都|审核|審核", clause)
            or label not in {"未经审计", "已审计", "未經審計", "已經審計"}):
        return
    owners = []
    for key, header in reading.headers.items():
        if (header.page in reading.unaligned or not set(header.refs) <= refs
                or header.page not in reading.pages):
            continue
        page = reading.pages[header.page]
        table = next(t for t in page.tables if t.table_id == key[1])
        if continuation and key != previous.table:
            continue
        for cols in _axes(table, header):
            if continuation and cols != previous.columns:
                continue
            marks = [i for i in cols if table.column_audit_statuses[i] == status]
            if len(marks) != 1:
                continue
            by_date = not continuation and clause.find(label) < re.search("依次为|分别为", clause).start()
            marked = table.column_periods[marks[0]] if by_date else None
            pattern = _duration([table.column_periods[i] for i in cols], header.dates, marked, label)
            if not pattern:
                continue
            head = _SUBJECT if continuation else rf"(?:{_SUBJECT}，{pattern}|{pattern}，{_SUBJECT})"
            listing = re.fullmatch(rf"{head}，?(?:依次为|分别为)(.+)", clause.strip())
            if not listing:
                continue
            cited = [reading.passages[k] for k in refs if k in reading.by_page[header.page]]
            spans = previous.spans if continuation else ()
            # A date-level marker may cover parallel rows on one printed axis. Require
            # a full, independently locatable, unique row for each named measure.
            amounts = (re.split(rf"，{_SUBJECT}(?:依次为|分别为)", listing[1]) if by_date else [listing[1]])
            for block in amounts:
                matches = list(_verified_rows(page, table, header, cols, label, status, block, cited,
                                              by_date=by_date))
                if len(matches) != 1 or matches[0] in spans:
                    break
                spans = (*spans, matches[0])
            else:
                owners.append(OrderedFlow(key, cols, spans))
    return owners[0] if len(owners) == 1 else None


def _verified_rows(page, table, header, cols, label, status, wording, cited, *, by_date):
    alignment = column_alignment(page, table, header)
    if not alignment or len(alignment["printed_markers"]) != 1:
        return
    mark, = alignment["printed_markers"]
    col = table.column_periods.index(mark["period"])
    if col not in cols or table.column_audit_statuses[col] != status:
        return
    for row in table.rows:
        if (row.alignment_status != "resolved" or any(row.column_periods or ())
                or row.page not in (None, header.page) or len(row.cells) != len(table.column_periods)
                or not _row_match(table, row, cols, label, None if by_date else col, wording)):
            continue
        span = row_span(row.cells, page.text)
        if not span or span[0] < header.end:
            continue
        start, end = header.start, span[1]
        original = page.text[start:span[0]]
        compact = "".join(original.split())
        if (not table.default_raw_unit or "".join(table.default_raw_unit.split()) not in compact
                or original.count(mark["text"]) != 1):
            continue
        covered = sum(max(0, min(end, p.end) - max(start, p.start)) for p in cited)
        if covered == end - start:
            yield span
