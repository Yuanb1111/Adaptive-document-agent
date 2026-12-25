"""Bind quoted rows to their own units and explicit calendar-date headers."""

from dataclasses import dataclass, field
from datetime import date
import re

from adaptive_document_agent.extraction.numeric_parser import parse_number
from adaptive_document_agent.extraction.normalizer import infer_unit_defaults
from adaptive_document_agent.extraction.unit_evidence import cell_unit_defaults, standalone_unit_declaration
from .brief_percentage_rows import PercentageRow
from .source_quotes import normalize_quote, continuous_quote_passages

_SCALES = {1: "", 1000: "thousand", 1_000_000: "million",
           1_000_000_000: "billion", 1_000_000_000_000: "trillion"}
_MONTHS = "January February March April May June July August September October November December".split()
_MONTH = "(?:" + "|".join(_MONTHS) + ")"
_DATE = re.compile(r"\b(" + _MONTH + r")\s+(\d{1,2}),?\s+((?:19|20)\d{2})\b", re.I)
_CHINESE_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日(?!\d)")
_MONTH_YEAR = re.compile(r"\b(" + _MONTH + r")\s+((?:19|20)\d{2})\b", re.I)
_CHINESE_MONTH_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})年\s*(\d{1,2})月(?!\s*\d|日)")
_DATE_HEADER = re.compile(
    r"(?:(?:as of|for the|the|year|years|months?|ended|ending|quarter|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+)*"
    r"(" + _MONTH + r")\s+(\d{1,2})(?:,?\s+((?:19|20)\d{2}))?[,]?", re.I)
_YEAR_HEADER = re.compile(r"(?:19|20)\d{2}(?:[\s,/–-]+(?:19|20)\d{2})*")
_DURATION_DATE = re.compile(
    r'(?<![\w])(?P<months>\d{1,3})\s+months?\s+(?:ended|ending)\s+'
    r'(?P<month>' + _MONTH + r')\s+(?P<day>\d{1,2}),?\s+(?P<year>(?:19|20)\d{2})\b', re.I)
_BASIS_START = re.compile(r"(?:/|\bper\s+)\s*", re.I)
_BASIS_WORDS = re.compile(r"[A-Za-z][\w²³-]*(?:(?:\s+|\s*/\s*)[A-Za-z][\w²³-]*)*")
_UNIT_NUMERATOR = re.compile(
    r"(?:[A-Za-z]{3}|US\$|HK\$|S\$|[$€£¥￥])\s*(?:in\s+)?"
    r"(?:thousands?|millions?|billions?|trillions?|['’]000s?)?", re.I)


def _basis_key(text):
    return re.sub(r"\s*/\s*", "/", " ".join(text.casefold().split()))


def _claim_keeps_basis(tail, basis):
    """Require the complete source denominator and a demonstrable boundary."""
    tail = tail.lstrip()
    if basis in {'unit', 'units'} and re.match(r'^(?:/\s*(?:台|单位)|每(?:台|单位))(?:[，。；、\s]|$)', tail):
        return True
    start = _BASIS_START.match(tail)
    if not basis:
        return start is None
    if start is None:
        return False
    remainder = _basis_key(tail[start.end():])
    if not remainder.startswith(basis):
        return False
    suffix = remainder[len(basis):]
    # A slash, hyphen, or another denominator word is not a boundary. Unknown
    # prose boundaries fail closed rather than accepting a shortened unit.
    comparison = re.match(r"^\s+(?:from|to)\s+(?:(?:[A-Z]{3}|US\$|HK\$|[$€£¥])\s*)?[+−(\-]?\d", suffix, re.I)
    # An explicitly quantified coordinated item starts a new claim; it is not
    # another word in this denominator. Each following amount is checked on
    # its own, so this never supplies a missing basis to the next item.
    coordination = re.match(r"^\s+(?:and|or)\s+(?:(?:[A-Z]{3}|US\$|HK\$|[$€£¥])\s*)?[+−(\-]?\d",
                            suffix, re.I)
    return bool(comparison or coordination or not suffix or re.match(r"^[.,;:)]|^\s+(?:in|during|as\s+of|for\s+the|"
                                      r"compared\s+with|versus|respectively)\b", suffix, re.I))


def canonical_quantity(currency, value, unit):
    """Equivalent currency/scale spellings, never currency conversion."""
    from .financial_formatter import normalize_currency_symbol
    aliases = {"k": "thousand", "m": "million", "mn": "million",
               "b": "billion", "bn": "billion", "percent": "%",
               "千": "thousand", "百万": "million", "十亿": "billion", "万亿": "trillion"}
    currencies = {"人民币": "RMB", "美元": "USD", "港元": "HKD", "欧元": "EUR", "元": "RMB"}
    return normalize_currency_symbol(currencies.get(currency, currency)).casefold(), value, aliases.get(unit, unit)


def _number(value):
    # parse_number owns accounting signs and scale parsing. No scale conversion
    # is authorized here: retain the numeric coefficient in the quoted cell.
    return format(value, ".15g")


@dataclass(frozen=True)
class QuotedCell:
    """Keep the grid identity before reducing evidence to allowed quantity sets."""
    table_id: str
    row: int
    column: int
    label: str
    raw: str
    period: str
    quantity: tuple[str, str, str]
    basis: str
    row_cells: tuple[str, ...]
    headers: tuple[str, ...]


@dataclass
class TableQuoteContext:
    cells: list[QuotedCell] = field(default_factory=list)
    quantities: set[tuple[str, str, str]] = field(default_factory=set)
    signed_numbers: set[str] = field(default_factory=set)
    misparsed_positive_numbers: set[str] = field(default_factory=set)
    dates: set[tuple[str, str, str]] = field(default_factory=set)
    duration_dates: set[tuple[int, str, str, str]] = field(default_factory=set)
    month_years: set[tuple[str, str]] = field(default_factory=set)
    bases: dict[tuple[str, str, str], set[str]] = field(default_factory=dict)
    percentages: set[str] = field(default_factory=set)
    percentage_rows: set[PercentageRow] = field(default_factory=set)

    def numeric_claim_text(self, text):
        """Exempt complete supported dates, never authorize their digits elsewhere."""
        from .quantity_notation import literal_quantity_text
        text = literal_quantity_text(text)
        text = _DURATION_DATE.sub(lambda m: ' ' if (
            int(m['months']), m['month'].casefold(), str(int(m['day'])), m['year'])
            in self.duration_dates else m[0], text)
        text = _DATE.sub(lambda m: " " if (m[1].casefold(), str(int(m[2])), m[3]) in self.dates
                        else m[0], text)
        text = _CHINESE_DATE.sub(lambda m: " " if 1 <= int(m[2]) <= 12 and (
            _MONTHS[int(m[2]) - 1].casefold(), str(int(m[3])), m[1]) in self.dates else m[0], text)
        text = _CHINESE_MONTH_YEAR.sub(lambda m: ' ' if 1 <= int(m[2]) <= 12 and (
            _MONTHS[int(m[2])-1].casefold(), m[1]) in self.month_years else m[0], text)
        # Narrative quotes may bind a shared month/day followed by several
        # years (June 30, 2023 and 2024). Only their evidenced pair is exempt.
        text = re.sub(r'(?<![\d年])(\d{1,2})月\s*(\d{1,2})日',
            lambda m: ' ' if 1 <= int(m[1]) <= 12 and any(
                month == _MONTHS[int(m[1])-1].casefold() and day == str(int(m[2]))
                for month,day,_ in self.dates) else m[0], text)
        # Only an exact, cited negative table cell authorizes accounting signs.
        # Parenthesized footnote indexes and positive cells retain their meaning.
        return re.sub(r'\(\s*(\d[\d,]*(?:\.\d+)?)\s*\)',
            lambda m: '-' + m[1] if '-' + _number(float(m[1].replace(',', ''))) in self.signed_numbers
            else m[0], text)

    def basis_errors(self, text):
        from .executive_brief import _MONEY_QUANTITY, _QUANTITY, _quantities
        from .quantity_notation import literal_quantity_text
        text = literal_quantity_text(text)
        money = list(_MONEY_QUANTITY.finditer(text))
        matches = money + [m for m in _QUANTITY.finditer(text)
                           if not any(a.start() <= m.start() and m.end() <= a.end() for a in money)
                           and (m['currency'] or m['currency_suffix'] or m['unit'])]
        errors = []
        for match in matches:
            for currency, value, unit in _quantities(match[0]):
                currency, value, unit = canonical_quantity(currency, value, unit)
                relevant = [bases for (c, v, u), bases in self.bases.items()
                            if value == v and (not currency or c == currency) and (not unit or u == unit)]
                supported = set().union(*relevant) if relevant else set()
                prefix_unit = (supported <= {'unit','units'} and
                               re.search(r'每(?:台|单位)\s*$',text[max(0,match.start()-6):match.start()]))
                if relevant and (len(supported) != 1 or not (prefix_unit or _claim_keeps_basis(
                        text[match.end():], next(iter(supported))))):
                    errors.append("amount changes or omits its source unit denominator: "
                                  + repr(match[0].strip()) + "; source bases=" + repr(sorted(supported)))
        return errors


def _located_header(value, source):
    """Recover whitespace from the actual source, never missing header words.

    Some PDF table extractors concatenate words inside raw_header_lines. Match
    the same character sequence and return its real source spacing; currency,
    scale and date parsing still use literal supplied page text.
    """
    needle = "".join(normalize_quote(value).split())
    if not needle:
        return ""
    text = normalize_quote(source)
    positions = [i for i, c in enumerate(text) if not c.isspace()]
    compact = "".join(text[i] for i in positions)
    start = compact.find(needle)
    if start < 0:
        return ""
    return text[positions[start]:positions[start + len(needle) - 1] + 1]


def _header_dates(table, source, locate=_located_header, *, duration_bindings=None):
    month_days, years, explicit = set(), set(), set()
    duration_dates = {}
    for raw in table.raw_header_lines:
        line = locate(raw, source)
        if not line:
            continue
        # Extracted headers can contain several date groups on one line. A
        # full match of only one group silently lost the interim dates and
        # incorrectly lent their years to the annual date (Dec 31, 2024).
        matches = list(_DATE_HEADER.finditer(line))
        remainder = _DATE_HEADER.sub('', line).strip(' ,')
        if matches and not remainder:
            for match in matches:
                pair = (match[1].casefold(), str(int(match[2])))
                month_days.add(pair)
                from adaptive_document_agent.extraction.period_header_geometry import MONTH_DURATION, month_count
                duration = re.search(MONTH_DURATION,match[0],re.I)
                if duration:
                    duration_dates.setdefault(str(month_count(duration[1]))+'M',set()).add(pair)
                elif re.search(r'\byears?\b',match[0],re.I):
                    duration_dates.setdefault('FY',set()).add(pair)
                if match[3]:
                    explicit.add((match[1].casefold(), str(int(match[2])), match[3]))
        elif _YEAR_HEADER.fullmatch(line):
            years.update(re.findall(r"(?:19|20)\d{2}", line))
    # Split year columns can qualify a single shared month/day header. With
    # several date groups the text no longer proves column alignment; never
    # fabricate the Cartesian product of unrelated interim/year-end dates.
    bound = set()
    for period in table.column_periods:
        if period and (flow := re.fullmatch(r'(FY|(?:1[0-2]|[1-9])M)((?:19|20)\d{2})',period,re.I)):
            for pair in duration_dates.get(flow[1].upper(),set()):
                if flow[2] in years:
                    bound.add((*pair,flow[2]))
        if period and re.fullmatch(r'(?:19|20)\d{2}-\d{2}-\d{2}', period):
            try:
                actual = date.fromisoformat(period)
            except ValueError:
                continue
            pair = (_MONTHS[actual.month - 1].casefold(), str(actual.day))
            if pair in month_days and str(actual.year) in years:
                bound.add((*pair, str(actual.year)))
    candidates = explicit | bound | ({(month, day, year) for month, day in month_days for year in years}
                                      if len(month_days) == 1 and not bound else set())
    valid = set()
    for month, day, year in candidates:
        try:
            date(int(year), [m.casefold() for m in _MONTHS].index(month) + 1, int(day))
        except ValueError:
            continue
        valid.add((month, day, year))
        if duration_bindings is not None:
            for duration, pairs in duration_dates.items():
                if duration.endswith('M') and (month, day) in pairs:
                    duration_bindings.add((int(duration[:-1]), month, day, year))
    return valid


def _mixed_column_unit(table, column, source, locate):
    """A mixed-unit header can support a column only in its literal source order."""
    from adaptive_document_agent.extraction.source_measures import aligned_column_unit
    unit = aligned_column_unit(table, column)
    if not unit or not unit.currency or len(table.raw_header_lines) != len(table.raw_header_cells):
        return None
    siblings = [aligned_column_unit(table, c) for c in range(1, len(table.headers)) if c != column]
    if not any(s and s != unit for s in siblings):
        return None
    # Check the actual tier(s) in the supplied source window, including a
    # wrapped denominator. A row-only excerpt cannot authorize a header.
    for row, original in zip(table.raw_header_cells, table.raw_header_lines):
        if column >= len(row) or not row[column]:
            continue
        literal = normalize_quote(" ".join(v for v in row if v))
        actual = locate(original, source)
        if not actual or "".join(literal.split()) != "".join(normalize_quote(actual).split()):
            return None
    return unit


def _column_basis(table, column, source, locate=_located_header):
    from .financial_formatter import split_unit_basis
    currency = canonical_quantity(table.column_currencies[column], "", "")[0]

    def source_basis(value):
        if not value:
            return ""
        located = locate(value, source)
        unit = infer_unit_defaults(located or value)
        if not unit.currency or canonical_quantity(unit.currency, "", "")[0] != currency:
            return ""  # A different currency's column cannot qualify this one.
        if not _BASIS_START.search(located or value):
            return ""
        if not located:
            return None
        text = located.strip()
        if text.startswith("(") and text.endswith(")"):
            text = text[1:-1].strip()
        # A literal "for <column>" scopes the declaration; it is not part
        # of the denominator. Require that exact column before removing it.
        qualifier = re.search(r"\s+for\s+(.+)$", text, re.I)
        if qualifier:
            header = table.headers[column] if column < len(table.headers) else ''
            if ''.join(normalize_quote(qualifier[1]).split()) != ''.join(normalize_quote(header).split()):
                return None
            text = text[:qualifier.start()].rstrip()
        numerator, basis = split_unit_basis(text)
        if not _UNIT_NUMERATOR.fullmatch(numerator) or not _BASIS_WORDS.fullmatch(basis):
            return None  # Do not extract a denominator from surrounding prose.
        return _basis_key(basis)

    # Explicit column units are more specific than a table-wide default. Only
    # inspect raw header declarations when no bound metadata defines a basis.
    column_basis = source_basis(table.headers[column]) if column < len(table.headers) else ""
    if column_basis is None or column_basis:
        return column_basis
    aligned = _mixed_column_unit(table, column, source, locate)
    if aligned:
        return _basis_key(aligned.raw_unit.split("/", 1)[1]) if "/" in aligned.raw_unit else ""
    for fields in ([table.unit_header, table.default_raw_unit], table.raw_header_lines):
        found = set()
        for value in fields:
            basis = source_basis(value)
            if basis is None:
                return None
            if basis:
                found.add(basis)
        if found:
            return next(iter(found)) if len(found) == 1 else None
    return ""


def _unit_supported(table, column, currency, scale, source, parsed, locate=_located_header, row_index=None,
                    quoted=''):
    """A column annotation cannot supply a unit absent from the cited context."""
    if parsed.currency and parsed.raw_unit:
        return True  # Already matched the explicit cell declaration above.
    aligned = _mixed_column_unit(table, column, source, locate)
    if aligned:
        return canonical_quantity(aligned.currency, "", "")[0] == currency and aligned.scale == scale
    fields = [table.unit_header, table.default_raw_unit, *table.raw_header_lines]
    if row_index is not None:
        heading = next((row.cells[0] for row in reversed(table.rows[:row_index])
                        if standalone_unit_declaration(row)), None)
        if heading:
            fields.append(heading)
    if column < len(table.headers):
        fields.append(table.headers[column])
    for value in fields:
        located = locate(value or '', source)
        if not located:
            continue
        unit = infer_unit_defaults(located)
        if (unit.currency and canonical_quantity(unit.currency, "", "")[0] == currency
                and (unit.scale or 1) == scale):
            return True
    from .brief_split_unit_header import paired_column_unit_supported
    return paired_column_unit_supported(table, column, currency, scale, source, quoted, locate)


def _quoted_complete_row(cells: list[str], quoted: str, table=None) -> bool:
    """Match ordered cells, allowing only attached numeric label footnotes.

    Analytical labels may omit attached footnotes retained in raw source.
    Do not remove words or numerical cells, or join discontinuous quotes.
    """
    literal = normalize_quote(" ".join(cells))
    if literal in quoted:
        return True
    if not cells or parse_number(cells[0]) is not None:
        return False
    label = re.escape(normalize_quote(cells[0]))
    values = re.escape(normalize_quote(" ".join(cells[1:])))
    # A physically attached superscript may be separated in the text layer.
    # Require its exact raw marker *and* identical remaining cells. Never
    # remove an arbitrary parenthesized first amount to make a row fit.
    if table is not None and table.positioned_percent_headers is not None:
        for raw in table.raw_cells:
            if not raw or not raw[0] or raw[1:] != cells[1:]:
                continue
            note = re.fullmatch(label + r'(\(\d+\))', normalize_quote(raw[0]))
            if note and re.search(r'(?<!\w)' + label + r'\s+' + re.escape(note[1]) +
                                  r'\s+' + values + r'(?![\w.])', quoted):
                return True
    # A single table-leader dot survives general quote normalization, which
    # deliberately keeps ordinary punctuation. Accept it only between this
    # exact label and the complete ordered cells, never across prose or cells.
    return bool(re.search(r"(?<!\w)" + label + r"(?:\(\d+\))*\s+(?:\.\s+)*"
                          + values + r"(?![\w.])", quoted))


def quoted_table_context(item, result, *, excerpts=None, retain_cells=False):
    """Return support only from a complete ordered row and one unambiguous table.

    Partial same-label rows also count as ambiguity. This prevents a shorter
    row in another table from supplying currency for a truncated quotation.
    Unit/header context must occur in the supplied excerpt for model requests.
    """
    pages = {page.page_number: page for page in result.document.pages}
    from functools import cache
    locate = cache(_located_header)  # Lives only for this validation, never across documents.
    context = TableQuoteContext()
    positive_coefficients = set()
    non_percentage_coefficients = set()
    literal_row_percentages = set()
    recovered_tables = {}
    passages = continuous_quote_passages(item.evidence, {number: p.text for number, p in pages.items()})
    # A chart axis is separate from its data grid. Require both the complete
    # grid row and the positioned axis unit in this item's own source quotes.
    from collections import defaultdict
    quoted_by_page = defaultdict(list)
    for passage in passages:
        quoted_by_page[passage.page].append(normalize_quote(passage.text))
    from .brief_last_column import quoted_last_column
    for number, quotes in quoted_by_page.items():
        page = pages.get(number)
        if page:
            source = excerpts.get(number, '') if excerpts is not None else page.text
            for quantity in quoted_last_column(page, quotes, source):
                context.quantities.add(quantity)
                if quantity[1].startswith('-'):
                    context.signed_numbers.add(quantity[1])
                    context.misparsed_positive_numbers.add(quantity[1][1:])
                else:
                    positive_coefficients.add(quantity[1])
    chart_units = defaultdict(set)
    for observation in result.observations:
        for axis in observation.evidence:
            if (axis.extraction_method != 'digital_chart_axis' or not axis.bbox or not axis.text
                    or axis.table_id != observation.effective_table_id
                    or not any(normalize_quote(axis.text) in text for text in quoted_by_page[axis.page])
                    or (excerpts is not None and normalize_quote(axis.text) not in
                        normalize_quote(excerpts.get(axis.page, '')))):
                continue
            key = (axis.page, axis.table_id, observation.row_id, observation.column_id, observation.raw_value)
            chart_units[key].add((observation.currency, observation.unit_scale, observation.period))
    for quote in passages:
        page = pages.get(quote.page)
        source = excerpts.get(quote.page, "") if excerpts is not None else (page.text if page else "")
        quoted = normalize_quote(quote.text)
        if not page or not quoted or quoted not in normalize_quote(source):
            continue
        # Literal narrative dates do not require a parsed table. Preserve
        # exact shared-date/year bindings; never borrow dates from the page.
        context.dates.update((m[1].casefold(),str(int(m[2])),m[3]) for m in _DATE.finditer(quote.text))
        context.month_years.update((m[1].casefold(),m[2]) for m in _MONTH_YEAR.finditer(quote.text))
        # Row units are independent of column units: ratio tables can mix (%)
        # and (times) rows under the same year columns. Require a complete
        # literal numeric row, never infer percentage from the metric name.
        for line in source.splitlines():
            if normalize_quote(line) not in quoted:
                continue
            row = re.fullmatch(r'.+?\(\s*%\s*\)(?:\s*\(\d+\))*\s+('
                r'(?:[+−-]?\d[\d,]*(?:\.\d+)?|\(\d[\d,]*(?:\.\d+)?\))'
                r'(?:\s+(?:[+−-]?\d[\d,]*(?:\.\d+)?|\(\d[\d,]*(?:\.\d+)?\)))*)\s*', line)
            if row:
                for cell in row[1].split():
                    parsed = parse_number(cell.replace('−', '-'))
                    if parsed is not None:
                        literal_row_percentages.add(_number(parsed.value))
        from .brief_quantity_geometry import wrapped_quantity_support
        context.quantities.update(wrapped_quantity_support(page, quote.text, source))
        from .brief_column_quantities import quoted_column_quantities
        context.quantities.update(quoted_column_quantities(page, quote.text, source))
        from .brief_literal_table_units import uniform_quoted_rows
        from .brief_row_quantities import quoted_row_quantities
        for quantity in uniform_quoted_rows(source, quote.text) | quoted_row_quantities(page, quote.text, source):
            context.quantities.add(quantity)
            if quantity[1].startswith('-'):
                context.signed_numbers.add(quantity[1])
                context.misparsed_positive_numbers.add(quantity[1][1:])
            else:
                positive_coefficients.add(quantity[1])
        for m in re.finditer(r'\b(' + _MONTH + r')\s+(\d{1,2}),?\s+((?:19|20)\d{2}(?:\s*(?:,|and|&)\s*(?:19|20)\d{2})*)',quote.text,re.I):
            context.dates.update((m[1].casefold(),str(int(m[2])),year) for year in re.findall(r'(?:19|20)\d{2}',m[3]))
        # Resolve each quoted row independently. A complete product table and
        # a second table's shared total must not invalidate unrelated rows.
        # Competing same-label rows still require identical complete bindings.
        plausible, matched = defaultdict(set), defaultdict(list)
        # The independent introductory reader runs before analytical extraction.
        # Recover literal aligned source rows locally when no parsed tables were
        # supplied; never borrow observations or mutate the run's document model.
        tables = page.tables
        if not tables:
            from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
            if page.page_number not in recovered_tables:
                recovered_tables[page.page_number] = BorderlessTableExtractor().extract(page, page.page_number)
            tables = recovered_tables[page.page_number]
        def row_scope(row):
            cells = [str(cell).strip() for cell in row.cells if cell and str(cell).strip()]
            labels = [cell for cell in cells if parse_number(cell) is None]
            values = [cell for cell in cells if parse_number(cell) is not None]
            return cells, labels, values

        # A parsed header fragment elsewhere on this page cannot suppress
        # complete literal rows absent from all parsed grids. Existing labelled
        # rows, including partial/unresolved rows, keep ownership and ambiguity.
        def label_key(label):
            return normalize_quote(re.sub(r"(?<=\w)(?:\(\d+\))+", "", label))
        protected_labels = {label_key(labels[0]) for table in tables for row in table.rows
                            if (labels := row_scope(row)[1])}
        recovered_rows = []
        if page.tables:
            from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
            parser = BorderlessTableExtractor()
            gaps = {label_key(candidate.label) for index, line in enumerate(quote.text.splitlines())
                    if (candidate := parser._parse_row(index, parser._clean_line(line)))
                    and label_key(candidate.label) not in protected_labels}
            if gaps:
                if page.page_number not in recovered_tables:
                    recovered_tables[page.page_number] = parser.extract(page, page.page_number)
                added = []
                for table in recovered_tables[page.page_number]:
                    # Newly recovered column roles/units/periods must be carried
                    # by this same continuous quotation, not a nearby table.
                    headers = [normalize_quote(locate(raw, source))
                               for raw in table.raw_header_lines if raw.strip()]
                    if not headers or any(not header or header not in quoted for header in headers):
                        continue
                    for row in table.rows:
                        cells, labels, values = row_scope(row)
                        if (not labels or not values or label_key(labels[0]) not in gaps
                                or label_key(labels[0]) in protected_labels
                                or row.alignment_status != "resolved"
                                or not _quoted_complete_row(cells, quoted, table)):
                            continue
                        recovered_rows.append((table, row))
                        if all(existing.table_id != table.table_id for existing in added):
                            added.append(table)
                tables = [*tables, *added]
        # Recovery adds only complete quote-local row gaps, never every row
        # from a newly parsed page. Original tables still participate unchanged.
        source_rows = [(table, row) for table in page.tables for row in table.rows] if page.tables else [
            (table, row) for table in tables for row in table.rows]
        for table, row in [*source_rows, *recovered_rows]:
            cells, labels, values = row_scope(row)
            if (not labels or not values or not all(normalize_quote(label) in quoted for label in labels)
                    or not any(normalize_quote(cell) in quoted for cell in values)):
                continue
            key = tuple(normalize_quote(label) for label in labels)
            plausible[key].add(table.table_id)
            if row.alignment_status == "resolved" and _quoted_complete_row(cells, quoted, table):
                matched[key].append((table, row))
        complete = []
        # An exact distinctive unit declaration inside the quotation scopes its
        # grid, even if another grid elsewhere repeats the same row label.
        # Row-only quotes and competing identical headers remain ambiguous.
        declarations = {t.table_id: {normalize_quote(locate(raw, source)) for raw in t.raw_header_lines
            if raw.strip().startswith('(') and raw.strip().endswith(')')
            and infer_unit_defaults(locate(raw, source)).currency} for t in tables}
        explicitly_quoted = {identifier for identifier, values in declarations.items()
                             if any(value in quoted for value in values)}
        if explicitly_quoted:
            excluded = {identifier for identifier, values in declarations.items()
                        if values and identifier not in explicitly_quoted}
            for key in plausible:
                plausible[key].difference_update(excluded)
                matched[key] = [(table,row) for table,row in matched[key] if table.table_id not in excluded]
        for key, rows in matched.items():
            if plausible[key] != {table.table_id for table, _ in rows}:
                continue
            if len(plausible[key]) > 1:
                signatures = {repr((row.cells, table.column_types, table.column_currencies,
                    table.column_scales, table.column_periods, table.column_audit_statuses,
                    [vars(cell_unit_defaults(table, next(i for i, candidate in enumerate(table.rows) if candidate is row),
                                             header)) for header in table.headers],
                    [_column_basis(table, col, source, locate) for col in range(len(table.column_currencies))]))
                    for table, row in rows}
                if len(signatures) != 1:
                    continue
            complete.extend(rows)
        for table, row in complete:
            context.dates.update(_header_dates(table, source, locate, duration_bindings=context.duration_dates))
            row_index = next(i for i, candidate in enumerate(table.rows) if candidate is row)
            if retain_cells:
                row_cells = tuple(str(c or '').strip() for c in row.cells)
                raw_headers = tuple(header for raw in table.raw_header_lines
                                    if (header := locate(raw, quote.text)))

            def retain(column, quantity, basis=''):
                if retain_cells and row_cells[0]:
                    period = table.column_periods[column] if column < len(table.column_periods) else None
                    context.cells.append(QuotedCell(table.table_id, row_index, column, row_cells[0],
                        row_cells[column], period or '', quantity, basis, row_cells, raw_headers))

            percent_cells = []
            positioned = table.positioned_percent_headers
            for column, cell in enumerate(row.cells):
                parsed = parse_number(str(cell).replace("−", "-")) if cell else None
                if parsed is None:
                    continue
                coefficient = _number(parsed.value / parsed.scale)
                if column >= len(table.column_types) or table.column_types[column] != 'percentage':
                    non_percentage_coefficients.add(coefficient)
                else:
                    # A mixed unit tier must locate the marker above this exact
                    # column. A margin label and another column's % are insufficient.
                    headers = ([positioned.get(column)] if positioned is not None else
                               [*table.headers, table.default_raw_unit, *table.raw_header_lines])
                    if any(value and re.search(r'[%％]|percent', value, re.I) and locate(value, source)
                           for value in headers):
                        context.percentages.add(coefficient)
                        percent_cells.append((column, coefficient))
                        retain(column, ('', coefficient, '%'))
                if parsed.value < 0 and parsed.unit in {None, "currency"}:
                    context.signed_numbers.add(coefficient)
                elif parsed.unit in {None, "currency"}:
                    positive_coefficients.add(coefficient)
                if (parsed.value < 0 and parsed.unit in {None, "currency"}
                        and not str(cell).lstrip().startswith(("-", "−"))):
                    context.misparsed_positive_numbers.add(coefficient.lstrip("-"))
                if column >= len(table.column_types) or table.column_types[column] not in {"amount", "numeric"}:
                    continue
                axis_units = chart_units.get((quote.page, table.table_id, row_index, column, cell), ())
                if len(axis_units) == 1 and column < len(table.column_periods):
                    currency, scale, period = next(iter(axis_units))
                    if currency and scale in _SCALES and period == table.column_periods[column]:
                        quantity = canonical_quantity(currency, coefficient, _SCALES[scale])
                        context.bases.setdefault(quantity, set()).add('')
                        retain(column, quantity)
                        continue
                defaults = cell_unit_defaults(table, row_index,
                    table.headers[column] if column < len(table.headers) else None, column)
                currency = (table.column_currencies[column]
                    if defaults.allow_column_defaults and column < len(table.column_currencies) else None) or defaults.currency
                scale = (table.column_scales[column]
                    if defaults.allow_column_defaults and column < len(table.column_scales) else None) or defaults.scale or 1
                if not currency or scale not in _SCALES or parsed.unit not in {None, "currency"}:
                    continue
                currency = canonical_quantity(currency, "", "")[0]
                if parsed.currency and canonical_quantity(parsed.currency, "", "")[0] != currency:
                    continue
                if parsed.raw_unit and parsed.scale != scale:
                    continue
                if not _unit_supported(table, column, currency, scale, source, parsed, locate, row_index,
                                       quoted=quoted):
                    continue
                basis = _column_basis(table, column, source, locate)
                if basis is None:
                    continue
                quantity = (currency, coefficient, _SCALES[scale])
                context.bases.setdefault(quantity, set()).add(basis)
                retain(column, quantity, basis)
            if (len(percent_cells) >= 2 and row.cells[0]
                    and len(percent_cells) == table.column_types.count('percentage')
                    and all(i < len(table.column_periods) and i < len(table.headers) for i, _ in percent_cells)):
                periods = tuple(table.column_periods[i] for i, _ in percent_cells)
                if (len(set(periods)) == len(periods)
                        and all(re.fullmatch(r'(?:FY|\d{1,2}M)?(?:19|20)\d{2}', p or '') for p in periods)
                        and len({table.headers[i] for i, _ in percent_cells}) == 1):
                    context.percentage_rows.add(PercentageRow(row.cells[0], quote.page, periods,
                                                              tuple(v for _, v in percent_cells)))
    context.quantities.update(q for q, bases in context.bases.items() if len(bases) == 1)
    context.misparsed_positive_numbers.difference_update(positive_coefficients)
    context.percentages.difference_update(non_percentage_coefficients)
    context.percentages.update(literal_row_percentages)
    return context
