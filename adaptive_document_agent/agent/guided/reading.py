"""Physical page addresses used by readers, reviewers and the export verifier."""
from collections import defaultdict
from dataclasses import dataclass
import json
import re

from .period_headers import header_trace, period_header
from .positioned_numbers import positioned_numbers


def encoded(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def byte_size(value):
    return len(encoded(value).encode("utf-8"))


@dataclass(frozen=True)
class Passage:
    page: int
    start: int
    end: int
    text: str


def split_passages(page, limit=900):
    """Partition without stripping text. Page numbers are physical, never printed folios."""
    text = page.text
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            for marker in ("\n\n", "\n", " "):
                at = text.rfind(marker, start + limit // 3, end)
                if at != -1:
                    end = at + len(marker)
                    break
        yield Passage(page.page_number, start, end, text[start:end])
        start = end


def section_names(document, number):
    return [s.title.strip() for s in document.outline if s.start_page <= number <= s.end_page]


def row_span(cells, text):
    """Locate a whole labelled row, with every cell, without inferring a quote from one number."""
    if not cells or not (cells[0] or "").strip():
        return None
    name = r"\s+".join(map(re.escape, cells[0].split()))
    values = r"\s+".join(re.escape(word) for cell in cells[1:] if cell for word in cell.split())
    if not values:
        return None
    # Optional literal dot leaders are part of the original quotation. Preserve
    # all punctuation inside the actual cell strings, including signs and %.
    pattern = r"(?m)^[^\S\n]*(" + name + r"(?:\s+[.…]+)*\s+" + values + r")[^\S\n]*$"
    matches = list(re.finditer(pattern, text))
    return matches[0].span(1) if len(matches) == 1 else None


def _printed_row(table, index, page, passages, header):
    span = row_span(table.rows[index].cells, page.text)
    if not span or header and span[0] < header.end:
        return {}
    lo, hi = span
    refs = [key for key, part in passages.items() if part.start < hi and part.end > lo]
    if not refs:
        return {}
    return dict(row_references=refs, printed_row=page.text[lo:hi], row_span=[lo, hi])


class Reading:
    def __init__(self, document, scope, issues=()):
        from .comparison import EXCLUDED
        allowed = set(scope)
        self.pages = {p.page_number: p for p in document.pages if p.page_number in allowed}
        if set(self.pages) != allowed or not allowed:
            raise ValueError("Physical page selection is empty or out of bounds")
        self.names = {p: section_names(document, p) for p in self.pages}
        self.unaligned = {source.page for issue in issues if issue.code == EXCLUDED
                          for source in issue.evidence if source.page in allowed}
        self.passages = {}
        self.by_page = defaultdict(dict)
        self.headers = {}
        self._tables = {}
        self._row_text = {}
        self._alignments = {}
        self.year_axes = {}
        self._figures = {}
        for n, page in self.pages.items():
            if axes := positioned_numbers(page):
                self.year_axes[n] = axes
            for i, passage in enumerate(split_passages(page), 1):
                key = f"P{n}.{i}"
                self.passages[key] = passage
                self.by_page[n][key] = passage.text
            local = {k: self.passages[k] for k in self.by_page[n]}
            for table in getattr(page, "tables", ()):
                self._tables[n, table.table_id] = table, local
                header = period_header(table, page, local)
                if header:
                    self.headers[n, table.table_id] = header

    def exhibit_trace(self, row):
        from .column_evidence import column_alignment
        key = row.page, row.source
        table, passages = self._tables[key]
        index = row.cells[0].row_id
        if (key, index) not in self._row_text:
            self._row_text[key, index] = _printed_row(
                table, index, self.pages[row.page], passages, self.headers.get(key))
        trace = {**header_trace(self, row), **self._row_text[key, index]}
        if key not in self._alignments:
            self._alignments[key] = column_alignment(self.pages[row.page], table, self.headers.get(key))
        if alignment := self._alignments[key]:
            trace["audit_alignment"] = alignment
        return trace

    def column_dates(self, refs):
        cited = set(refs)
        return {day for h in self.headers.values() if cited.issuperset(h.refs)
                for day in h.dates.values()}

    def figures(self, kind, allowed):
        """Compute full printed lists before scope filtering, so a missing page cannot promote a subtotal."""
        from .figure_sources import catalog
        if not kind:
            return []
        if kind not in self._figures:
            self._figures[kind] = tuple(catalog(self, kind, set(self.pages)))
        return [c for c in self._figures[kind] if set(c.pages) <= set(allowed)]

    def resolve(self, refs, allowed=None):
        if not refs or len(set(refs)) != len(refs):
            raise ValueError("Cite distinct original passage IDs")
        resolved = []
        for key in refs:
            passage = self.passages.get(key)
            if (not passage or len(passage.text.strip()) < 8
                    or allowed is not None and passage.page not in allowed):
                raise ValueError(f"Use a substantive original passage within the supplied scope instead of {key}")
            resolved.append(passage)
        return resolved

    def packet(self, pages):
        return [dict(page=n, headings=self.names[n], passages=self.by_page[n]) for n in sorted(set(pages))]

    def windows(self, limit=132_000):
        """Scan every selected character. A scan response can point only into its own window."""
        current, size = [], 0
        for p, page in self.pages.items():
            record = dict(page=p, headings=self.names[p], text=page.text)
            weight = byte_size(record)
            if weight > limit:
                for key, text in self.by_page[p].items():
                    piece = dict(page=p, headings=self.names[p], fragment=key, text=text)
                    if size + byte_size(piece) > limit and current:
                        yield current
                        current, size = [], 0
                    current.append(piece)
                    size += byte_size(piece)
                continue
            if current and weight + size > limit:
                yield current
                current, size = [], 0
            current.append(record)
            size += weight
        if current:
            yield current


_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?%?")


def number_literals(text):
    """Keep the digit groups and their order for a constrained shortening request."""
    return _NUMBER.findall(text.replace("％", "%"))


def tokens(text):
    return {t.replace(",", "") for t in number_literals(text)}


def _source_tokens(text):
    from adaptive_document_agent.services.calendar_claims import split_calendar_dates
    amounts, _ = split_calendar_dates(text)
    return tokens(amounts)


class MissingNumbers(ValueError):
    def __init__(self, values):
        self.values = sorted(values)
        super().__init__("Numbers not present in this point's cited passages: " + ", ".join(self.values))


def _available_numbers(reading, allowed, references):
    for number in sorted(allowed):
        for key, text in reading.by_page[number].items():
            if (references is None or key in references) and len(text.strip()) >= 8:
                yield key, _source_tokens(text)


def number_locations(reading, allowed, values, *, references=None):
    """Locate possible citations locally, never attach an amount by numeric coincidence."""
    addresses = {n: [] for n in sorted(values)}
    for key, available in _available_numbers(reading, allowed, references):
        for token in available & addresses.keys():
            addresses[token].append(key)
    return addresses


def missing_number_hint(reading, allowed, values, *, references=None):
    """Flag possible omitted groups of zeros for rereading, never authorize a conversion."""
    matches = number_locations(reading, allowed, values, references=references)
    hints = {k: v[:8] for k, v in matches.items()}
    message = f"Possible locations in supplied originals: {hints}. "
    missing = {v for v, refs in matches.items() if not refs and v.isdigit() and len(v) >= 3}
    if missing:
        longer = {v + "000" * groups for v in missing for groups in range(1, 4)}
        candidates = {}
        for key, available in _available_numbers(reading, allowed, references):
            for token in sorted(available & longer):
                candidates.setdefault(token, []).append(key)
        if candidates:
            examples = {k: v[:3] for k, v in list(candidates.items())[:4]}
            message += (f"Different printed numbers with trailing zeros: {examples}. These are NOT "
                        "matches. Check the original wording and copy its exact amount and unit. "
                        "Do not rescale a narrative amount to the exhibit unit. ")
    return message


def check_literals(copy, passages, *, column_dates=()):
    """Do not license new digits, re-scaled amounts or percentages in generated prose."""
    from adaptive_document_agent.services.calendar_claims import mask_translated_dates
    available = set()
    for passage in passages:
        available.update(_source_tokens(passage.text))
    if "月" in copy:
        copy = mask_translated_dates(copy, [p.text for p in passages], column_dates=column_dates)
    unsupported = tokens(copy) - available
    if unsupported:
        raise MissingNumbers(unsupported)


def source_numbers(page, reading, rows):
    pages = {reading.passages[ref].page for point in page.points for ref in point.references}
    pages.update(rows[choice.row].page for choice in page.rows)
    if getattr(page, "figure", None):
        from .category_exhibit import resolve_figure
        pages.update(resolve_figure(page.figure, reading).pages)
    return sorted(pages)


def quoted_calendar_text(text, quotes, result):
    """Apply the same date proof when checking a decision after conversion to BriefQuote."""
    from adaptive_document_agent.services.calendar_claims import mask_translated_dates
    pages = {q.page for q in quotes}
    if not pages or not pages.issubset(result.guided_report.scope):
        return text
    reading = Reading(result.document, pages)
    refs = set()
    for quote in quotes:
        candidates = [k for k, raw in reading.by_page[quote.page].items() if raw.strip() == quote.text]
        if len(candidates) != 1:
            return text
        refs.add(candidates[0])
    return mask_translated_dates(text, [reading.passages[k].text for k in refs],
                                 column_dates=reading.column_dates(refs))
