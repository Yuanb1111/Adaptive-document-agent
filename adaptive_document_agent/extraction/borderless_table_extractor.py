"""Fallback extraction for tables expressed by aligned text rather than borders."""

import re
from dataclasses import dataclass

from adaptive_document_agent.document_model.period_semantic_validator import format_period_label
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from adaptive_document_agent.utils.ids import stable_id

from .normalizer import infer_unit_defaults
from .column_roles import explicit_percentage
from .borderless_layout import source_lines, column_anchors, header_supported_anchors, align_sparse_values, geometric_headers, is_wrapped_label, geometric_audit_statuses
from .period_header_geometry import crossed_snapshot_periods, geometric_periods, MONTH_DURATION, month_count, period_header_start
from .table_footnotes import starts_numbered_notes
from .borderless_header_bands import (
    calendar_row, captioned_fields, dated_column_groups, dated_measure_units, ruled_field_labels,
)
from .unit_evidence import MONEY_BAND

_VALUE = re.compile(r"(?<![A-Za-z0-9])(?:(?:(?:RMB|CNY|HKD|USD|EUR|GBP|HK\$|US\$)(?=\d{1,3},\d{3}))?"
                    r"\(?[+-]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\)?[%％]?|N/A(?![A-Za-z])|[—–]|-(?!\S))")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_PERIOD_TOKEN = re.compile(r"\b(?:(?:of|FY|CY|H[12]|[12]H|Q[1-4])\s*)?(?:19|20)\d{2}(?:\s*(?:H[12]|[12]H|Q[1-4]))?\b", re.I)
_WORD = re.compile(r"[%A-Za-z][%A-Za-z/-]*")


@dataclass(frozen=True)
class _CandidateRow:
    line_index: int
    label: str
    values: list[str]
    boxes: tuple[tuple[float, float], ...] = ()


class BorderlessTableExtractor:
    """Recognize dense, aligned numeric row runs without assuming document type."""

    def extract(self, page: object, page_number: int) -> list[ExtractedTable]:
        if hasattr(page, "extract_text"):
            text = page.extract_text(x_tolerance=2, y_tolerance=3) or ""
        else:
            text = getattr(page, "text", "") or ""
        from .borderless_layout import reading_words
        words = reading_words(page) if not hasattr(page, 'extract_words') else None
        sources = source_lines(page, text, self._clean_line, words=words)
        lines = [self._clean_line(source.text) for source in sources]
        candidates = []
        for index, line in enumerate(lines):
            # Date superheaders and labelled year tiers are retained as header
            # evidence, never numeric body rows. Require a nearby year tier
            # for date fragments so a real metric containing a day is kept.
            is_year_tier = self._year_tier(lines, index)
            date_fragment = self._date_header(line)
            nearby_year_tier = any(self._year_tier(lines, i)
                                  for i in range(index+1, min(index+4,len(lines))))
            if is_year_tier or date_fragment and nearby_year_tier:
                continue
            if row := self._parse_row(index, line, minimum_values=1):
                matches = list(_VALUE.finditer(sources[index].text))[-len(row.values):]
                boxes = [sources[index].bounds(m.start(), m.end()) for m in matches]
                if [m.group() for m in matches] == row.values and all(boxes):
                    row = _CandidateRow(index, row.label, row.values, tuple(boxes))
                candidates.append(row)
        groups = self._groups(candidates, lines)
        tables: list[ExtractedTable] = []
        for group_index, group in enumerate(groups):
            maximum_values = max(len(row.values) for row in group)
            year_index, years = self._nearest_year_header(lines, group[0].line_index, allow_single=maximum_values == 1)
            has_dot_leaders = sum(bool(re.search(r'(?:\.\s*){2,}', lines[row.line_index])) for row in group) >= 2
            if maximum_values == 1:
                edges = [r.boxes[0][1] for r in group if len(r.boxes) == 1]
                aligned = len(edges) == len(group) and len(edges) >= 2 and max(edges) - min(edges) <= 3
                if not has_dot_leaders and not (years and aligned):
                    continue
            if len(group) < 2 and not (years and maximum_values >= 3):
                continue
            if not years and not has_dot_leaders:
                continue
            reference = (year_index is not None and len(years) + 1 == maximum_values
                         and re.match(r"(?i)^(notes?|references?|refs?\.?|附注|附註)\s+(?=(?:19|20)\d{2})", lines[year_index]))
            measure_count = maximum_values - int(bool(reference))
            periods = self._expand_periods(years, measure_count, lines, year_index)
            start = period_header_start(lines, year_index) if year_index is not None else 0
            if year_index is not None and all(_YEAR.fullmatch(year) for year in years):
                resolved = geometric_periods(sources[start:year_index], sources[year_index], measure_count)
                if resolved:
                    periods = resolved
            headers = self._headers(lines, year_index, group[0].line_index, maximum_values)
            anchors = column_anchors([list(r.boxes) for r in group if len(r.values) == maximum_values], maximum_values)
            crossed = None
            if (anchors and year_index and not reference and 0 < len(years) < measure_count
                    and not any(periods)):
                # Unlike repeated measure columns, these two tiers can have
                # different spans. Require the physical rules for both tiers.
                crossed = crossed_snapshot_periods(sources[year_index-1], sources[year_index], page, anchors)
                if crossed:
                    periods = crossed
            if anchors is None and year_index is not None:
                anchors = header_supported_anchors([list(r.boxes) for r in group], sources[year_index], maximum_values)
            vertical_header = next((i for i in range(group[0].line_index-1, max(-1, group[0].line_index-8), -1)
                                    if self._period_from_line(lines[i])), None) if year_index is None else None
            header_sources = (sources[year_index+1:group[0].line_index] if year_index is not None else
                              sources[max(0, vertical_header-4):vertical_header] if vertical_header is not None else [])
            if anchors and any(s.spans for s in header_sources):
                # Wrapped labels live left of data columns, even when their
                # repeated words superficially resemble a textual header.
                data_left = anchors[1][0] - anchors[2]*.45
                header_sources = [s for s in header_sources if s.spans and max(p[3] for p in s.spans) >= data_left]
                if year_index is not None:
                    header_lines = lines[:year_index+1] + [s.text for s in header_sources]
                    headers = self._headers(header_lines, year_index, len(header_lines), maximum_values)
            positioned = {} if words and any(
                re.search(r'(?<!\S)\(?[%％]\)?(?!\S)', line.text) and len(line.spans) > 1
                for line in header_sources) else None
            headers = geometric_headers(header_sources, anchors, headers, percent_headers=positioned)
            from .grouped_unit_headers import grouped_unit_headers
            grouped = grouped_unit_headers(header_sources,
                sources[max(0,year_index-3):year_index] if year_index is not None else [], anchors)
            if grouped:
                headers = grouped
            group_names, band_sources = {}, []
            titled = captioned_fields(sources, group, maximum_values, page) if year_index is None else None
            if titled:
                headers, group_names, band_sources, date = titled
                periods = [date] * maximum_values
            elif not reference and year_index is not None and len(years) == measure_count:
                bands = dated_column_groups(sources, year_index, measure_count, page)
                if bands:
                    periods, group_names, band_sources = bands
            elif not reference and not any(periods):
                fields = ruled_field_labels(sources, group[0].line_index, maximum_values, page, anchors)
                if fields:
                    headers, band_sources = fields
                    # A distant year row from a prior table cannot own this
                    # separately ruled field tier and its own repeated units.
                    year_index, years, header_sources = None, [], []
            if crossed:
                headers = [crossed[i] if h == f"column_{i+2}" else h for i, h in enumerate(headers)]
            if year_index is not None:
                from .grouped_unit_headers import qualified_year_periods
                periods = qualified_year_periods(sources[year_index], sources[max(0,year_index-3):year_index], periods)
            audit_statuses = (geometric_audit_statuses(header_sources, sources[year_index], measure_count,
                                                       crossed_anchors=anchors if crossed else None)
                              if year_index is not None else ["unknown"] * maximum_values)
            if reference:
                periods = [None, *periods]
                audit_statuses = ["unknown", *audit_statuses]
                headers[0] = reference.group(1)
            alignments = {r.line_index: align_sparse_values(r.values, r.boxes, anchors, maximum_values)
                          for r in group if len(r.values) < maximum_values}
            row_specs = self._rows_with_sections(group, lines, maximum_values, alignments=alignments, header_index=year_index, sources=sources)
            raw_specs = self._rows_with_sections(group, lines, maximum_values, alignments=alignments,
                header_index=year_index, sources=sources, preserve_period_headers=True, anchors=anchors)
            raw_rows = [list(cells) for cells, _, _ in raw_specs]
            if vertical_header is not None:
                raw_rows.insert(0, [sources[vertical_header].text, *([None] * maximum_values)])
            raw_header_sources = (sources[start:group[0].line_index] if year_index is not None
                                  else header_sources)
            from .comparison_context import movement_subject
            title_lines = []
            if year_index is not None and year_index >= 5:
                # A two-line title can straddle the retained header window.
                extra = lines[max(0,year_index-6):start]
                current = " ".join(s.text for s in raw_header_sources)
                if not movement_subject(current) and movement_subject(" ".join([*extra, current])):
                    title_lines = extra
            # Label footnote markers are literal source content. Analytical
            # labels may omit attached notes; the appendix must retain them.
            for row in group:
                original = sources[row.line_index].text
                matches = list(_VALUE.finditer(original))[-len(row.values):]
                if [m.group() for m in matches] == row.values:
                    literal_label = re.sub(r'(?:\s*\.\s*){2,}', ' ', original[:matches[0].start()]).strip(' .:')
                    if literal_label != row.label:
                        for cells in raw_rows:
                            if cells[0] and cells[0].endswith(row.label):
                                cells[0] = cells[0][:-len(row.label)] + literal_label
                                break
            body_end = group[-1].line_index + 1
            if raw_rows and not raw_rows[-1][0]:
                for index in range(body_end, min(len(sources), body_end + 2)):
                    values = [m.group() for m in _VALUE.finditer(sources[index].text)]
                    if values == raw_rows[-1][1:]:
                        body_end = index + 1
                        break
            body_sources = sources[group[0].line_index:body_end]
            bbox = None
            if body_sources and all(s.spans and s.top is not None and s.bottom is not None for s in body_sources):
                bbox = (min(span[2] for s in body_sources for span in s.spans),
                        min(s.top for s in body_sources), max(span[3] for s in body_sources for span in s.spans),
                        max(s.bottom for s in body_sources))
            has_ambiguous_rows = any(ambiguous for _, _, ambiguous in row_specs)
            context_start = max(0, (year_index if year_index is not None else group[0].line_index) - 8)
            context = " ".join(lines[context_start : group[0].line_index + 1])
            unit, scale, currency, raw_unit = self._defaults(context)
            # A percent symbol somewhere in nearby prose or a mixed unit tier
            # is not a table-wide declaration. Columns carry scoped units.
            if unit == 'percent' and not any(re.fullmatch(r'\s*\(?\s*[%％]\s*\)?\s*', s.text)
                                             for s in raw_header_sources):
                unit, scale, currency, raw_unit = None, None, None, None
            table_id = stable_id("borderless_table", page_number, group_index, group[0].line_index, group[-1].line_index)
            from .reporting_scope import unit_qualified_title
            context_label = unit_qualified_title([s.text for s in raw_header_sources]) or self._context_label(
                lines, year_index if year_index is not None else group[0].line_index)
            if titled:
                context_label = band_sources[0] if group_names else None
            elif group_names:
                # Partial lines from adjacent columns are not a common title.
                context_label = None
            elif year_index is not None and band_sources:
                context_label = band_sources[0]
            leaf_units = {}
            if paired := dated_measure_units(sources, year_index, group[0].line_index, page, headers, periods):
                leaf_units, context_label = paired
                if context_label:
                    band_sources.append(context_label)
                # Each printed unit belongs only to the field above it.
                unit, scale, currency, raw_unit = None, None, None, None
            col_types = ["label"]
            col_currs: list[str | None] = [None]
            col_scales: list[float | None] = [None]
            for h in headers:
                h_cf = h.casefold()
                if explicit_percentage(h):
                    col_types.append("percentage")
                    col_currs.append(None)
                    col_scales.append(1.0)
                elif any(kw in h_cf for kw in ("multiple", "times")):
                    col_types.append("ratio")
                    col_currs.append(None)
                    col_scales.append(1.0)
                elif any(kw in h_cf for kw in ("days", "dso", "dio", "dpo")):
                    col_types.append("days")
                    col_currs.append(None)
                    col_scales.append(1.0)
                elif any(kw in h_cf for kw in ("volume", "quantity", "units")) or re.match(r"number\s*of\b", h_cf):
                    col_types.append("count")
                    col_currs.append(None)
                    col_scales.append(1.0)
                else:
                    col_types.append("amount")
                    col_currs.append(currency)
                    col_scales.append(scale)

            if reference:
                col_types[1], col_currs[1], col_scales[1] = "reference", None, None
            for column, printed in leaf_units.items():
                col_currs[column] = infer_unit_defaults(printed).currency
                col_scales[column] = 1000 if col_types[column] == "count" else 1
            tables.append(
                ExtractedTable(
                    table_id=table_id,
                    page=page_number,
                    headers=["label", *headers],
                    column_periods=[None, *periods],
                    column_types=col_types,
                    column_currencies=col_currs,
                    column_scales=col_scales,
                    column_audit_statuses=["unknown", *audit_statuses],
                    rows=[TableRow(cells=list(cells), page=page_number, column_periods=row_periods,
                                   alignment_status="ambiguous" if ambiguous else "resolved") for cells, row_periods, ambiguous in row_specs],
                    raw_cells=raw_rows,
                    raw_cells_include_headers=False,
                    bbox=bbox,
                    raw_header_lines=[s.text for s in raw_header_sources],
                    positioned_percent_headers=positioned,
                    positioned_column_groups=group_names,
                    positioned_column_units=leaf_units,
                    raw_context_lines=title_lines + band_sources,
                    unit_header=next((s.text for s in raw_header_sources if re.search(
                        r'(?i)\b(?:RMB|CNY|USD|HKD|EUR|GBP)\b.*\b(?:thousands?|millions?|billions?)\b', s.text)), None),
                    raw_body_lines=[s.text for s in body_sources],
                    confidence=0.68 if years or vertical_header is not None else 0.55,
                    default_unit=unit,
                    default_raw_unit=raw_unit,
                    default_unit_scale=scale,
                    default_currency=currency,
                    context_label=context_label,
                    warnings=["Recovered from aligned text because no bordered table structure was detected."] +
                             (["Period header scope is ambiguous; raw header evidence retained without assigning durations."] if years and any(p is None for p in periods[int(bool(reference)):]) else []) +
                             (["Sparse rows have ambiguous column alignment; raw cells retained but not interpreted."] if has_ambiguous_rows else []),
                )
            )
        from .comparison_context import paired_schedule_context
        paired_schedule_context(tables)
        return tables

    @staticmethod
    def _date_header(line):
        return re.fullmatch(r'(?i)(?:(?:for\s+the\s+)?year\s*ended\s*|ended\s*)?'
            r'(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?', line)

    @classmethod
    def _year_tier(cls, lines, index):
        line = lines[index]
        if cls._nearest_year_header([line, ''], 1)[0] is None:
            return False
        prefix = line[:_PERIOD_TOKEN.search(line).start()].strip()
        from .source_period_groups import REFERENCE_HEADER
        if REFERENCE_HEADER.fullmatch(prefix):
            return True
        # Labelled year tiers need an immediately preceding date caption.
        # A metric whose amounts happen to be 2021/2022 remains a body row.
        return not prefix or index > 0 and bool(cls._date_header(lines[index-1]))

    @staticmethod
    def _parse_row(index: int, line: str, *, minimum_values: int = 2) -> _CandidateRow | None:
        # Only attached label annotations, including consecutive markers and a
        # marker after a closing label parenthesis. Whitespace-separated '(2)'
        # remains an accounting value. Mask rather than shift source offsets.
        line = re.sub(r"(?<=[A-Za-z\u3400-\u9fff])(?P<close>\)*)(?P<notes>(?:\(\d+\))+)(?=\s|\.|$)",
                      lambda match: match.group("close") + " " * len(match.group("notes")), line)
        # A list marker preceding a word belongs to the label, not the first
        # value. Keep real minus signs, parenthesised losses and empty cells.
        line = re.sub(r"^\s*[–—•-]\s+(?=[A-Za-z\u3400-\u9fff])", "", line)
        # Literal parenthesized note references are part of the label, even
        # on a wrapped line. The original offsets and note text are retained.
        notes = list(re.finditer(r"(?i)\((?:notes?|refs?\.?|附注|附註)\s*\d+[a-z]?\)", line))
        # Numerical endpoints within an explicitly denominated range and
        # a scale in a unit declaration are part of the printed row name.
        notes.extend(re.finditer(r"(?i)\((?:in\s+)?(?:[a-z]{3}|[a-z]{1,3}\$|[$€£¥])\s*['’]000\)", line))
        if band := MONEY_BAND.match(line):
            notes.append(band)
        matches = [m for m in _VALUE.finditer(line)
                   if not any(n.start() <= m.start() < n.end() for n in notes)]
        if len(matches) < minimum_values:
            return None
        if len(matches) == 1 and matches[0].start() and not line[matches[0].start()-1].isspace():
            # A fractional suffix in prose (e.g. RMB33.8) is not a numeric
            # cell. Single-column recovery still requires a literal separator.
            if not re.search(r'(?:\.\s*){2,}$', line[:matches[0].start()]):
                return None
        # Numeric substrings do not make a tabular row. Dates in wrapped prose
        # (e.g. 'March 31, 2025 had been settled.') used to be appended to the
        # preceding table and reported as unresolved sparse financial data.
        # Require discrete cells and a completed numeric tail; keep lightweight
        # punctuation/footnote markers, but never silently discard prose.
        if any(not re.fullmatch(r"\s+", line[left.end():right.start()])
               for left, right in zip(matches, matches[1:])):
            return None
        if not re.fullmatch(r"(?:\s|[*,.;†‡]|\([a-z]\))*", line[matches[-1].end():], re.I):
            return None
        label = re.sub(r"(?:\s*\.\s*){2,}", " ", line[: matches[0].start()]).strip(" .:")
        if len(re.findall(r"[A-Za-z]", label)) < 2 or len(label) > 110:
            return None
        if BorderlessTableExtractor._period_from_line(line):
            return None
        values = [match.group(0) for match in matches]
        label_years = set(_YEAR.findall(label))
        value_years = [value.strip("()+-,") for value in values if _YEAR.fullmatch(value.strip("()+-,"))]
        if (
            any(value in label_years for value in value_years)
            or len(value_years) != len(set(value_years))
            or (label[:1].islower() and value_years)
        ):
            return None
        return _CandidateRow(index, label, values)

    @staticmethod
    def _clean_line(line: str) -> str:
        """Remove PDF glyph placeholders without altering reported values."""
        cleaned = re.sub(r"\s*\(cid(?::|\s)*\d+\)\s*", " ", line, flags=re.IGNORECASE)
        cleaned = re.sub(r"\ufffdC(?=\s|$)", "—", cleaned)
        return " ".join(cleaned.split())

    @staticmethod
    def _groups(candidates: list[_CandidateRow], lines: list[str]) -> list[list[_CandidateRow]]:
        groups: list[list[_CandidateRow]] = []
        for row in candidates:
            if not groups:
                groups.append([row])
                continue
            prior = groups[-1][-1]
            gap = row.line_index - prior.line_index
            intervening = lines[prior.line_index + 1 : row.line_index]
            new_year_header = any(len(_YEAR.findall(line)) >= 2 for line in intervening)
            narrative_break = any(len(line) > 115 or line.endswith('.') and not re.search(r'(?:\.\s*){2,}$',line)
                                  for line in intervening)
            notes_boundary = any(starts_numbered_notes(lines, i)
                                 for i in range(prior.line_index + 1, row.line_index))
            if gap > 4 or new_year_header or narrative_break or notes_boundary:
                groups.append([row])
            else:
                groups[-1].append(row)
        return groups

    @staticmethod
    def _nearest_year_header(lines: list[str], first_row: int, *, allow_single=False) -> tuple[int | None, list[str]]:
        for index in range(first_row - 1, max(-1, first_row - 40), -1):
            if starts_numbered_notes(lines, index):
                break
            if dates := calendar_row(lines[index]):
                return index, dates
            matches = list(_PERIOD_TOKEN.finditer(lines[index]))
            years = [re.sub(r'^of', '', m.group().replace(" ", ""), flags=re.I) for m in matches]
            # A contiguous header tier, not dates scattered through prose.
            # A literal year tier may carry attached source note markers. Keep
            # the original header/coordinates, ignoring ONLY those markers in
            # the syntactic tier test (never parentheses in a numeric body).
            annotation = r'(?:\s|\(\d{1,2}\)|[*†‡])*'
            if (len(years) >= (1 if allow_single else 2)
                    and re.fullmatch(annotation, lines[index][matches[-1].end():])
                    and all(re.fullmatch(annotation, lines[index][a.end():b.start()])
                            for a,b in zip(matches,matches[1:]))):
                years = [re.sub(r"^((?:19|20)\d{2})(H[12]|[12]H|Q[1-4])$", r"\2\1", y, flags=re.I) for y in years]
                years = [re.sub(r"^H([12])", r"\1H", y, flags=re.I) for y in years]
                return index, years
        return None, []

    @staticmethod
    def _expand_periods(years: list[str], width: int, lines: list[str], year_index: int | None) -> list[str | None]:
        if not years or width % len(years):
            return [None] * width
        if any(not _YEAR.fullmatch(year) for year in years):
            return [year for year in years for _ in range(width // len(years))]
        context = " ".join(lines[max(0, (year_index or 0) - 4) : (year_index or 0) + 1]).casefold()
        labels = list(years)
        duplicate_at = next((index for index, year in enumerate(years) if year in years[:index]), None)
        dates = BorderlessTableExtractor._date_labels(context)
        month_match = re.search(MONTH_DURATION, context, re.I)
        if year_index is not None and any(re.fullmatch(r'\s*months?(?:\s+ended)?\s*', line, re.I)
                                          for line in lines[max(0, year_index-4):year_index]):
            # The count on a separate tier needs geometric ownership.
            return [None] * width
        if re.search(r"\byears\s*ended\b", context) and month_match:
            # A repeated year alone cannot locate a boundary between two
            # year groups. Require the positions of both printed superheaders.
            return [None] * width
        if re.search(r"as\s+(?:of|at)", context) and month_match and not re.search(r"year\s*ended", context):
            return [None] * width  # Date superheaders need geometry, not a flow-duration guess.
        if duplicate_at is not None and re.search(r"year\s*ended", context) and month_match:
            month_label = f"{month_count(month_match.group(1))}M"
            labels = [f"FY{year}" if index < duplicate_at else f"{month_label}{year}" for index, year in enumerate(years)]
        elif duplicate_at is not None and re.search(r"as\s+(?:of|at)", context) and len(dates) >= 2:
            date_split = years.index(years[duplicate_at])
            trailing = len(years) - date_split
            later_dates = dates[-trailing:]
            base_date = dates[0]
            labels = [
                f"{year}-{base_date}" if index < date_split else f"{year}-{later_dates[index - date_split]}"
                for index, year in enumerate(years)
            ]
        elif re.search(r"years?\s*ended", context) and not re.search(r"months?", context):
            labels = [f"FY{year}" for year in years]
        elif not re.search(r"year\s*ended", context) and month_match:
            month_label = f"{month_count(month_match.group(1))}M"
            labels = [f"{month_label}{year}" for year in years]
        repeats = width // len(labels)
        if re.search(r"year\s*ended", context) and re.search(r"months?", context) and (duplicate_at is None or not month_match):
            return [None] * width  # Geometry, not word order, must resolve the split.
        return [label for label in labels for _ in range(repeats)]

    @staticmethod
    def _date_labels(context: str) -> list[str]:
        months = {
            "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
            "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
        }
        labels: list[str] = []
        for match in re.finditer(r"\b(" + "|".join(months) + r")\s*(\d{1,2})\b", context):
            label = f"{months[match.group(1)]:02d}-{int(match.group(2)):02d}"
            if label not in labels:
                labels.append(label)
        for match in re.finditer(r"\b(\d{1,2})\s+(" + "|".join(months) + r")\b", context):
            label = f"{months[match.group(2)]:02d}-{int(match.group(1)):02d}"
            if label not in labels:
                labels.append(label)
        return labels

    @staticmethod
    def _headers(lines: list[str], year_index: int | None, first_row: int, width: int) -> list[str]:
        if year_index is None:
            return [f"column_{index + 2}" for index in range(width)]
        context_lines = lines[year_index + 1 : first_row]
        years = _YEAR.findall(lines[year_index])
        if years and width % len(years) == 0:
            measure_count = width // len(years)
            repeated_phrases = [
                phrase
                for line in context_lines
                if not line.startswith("(") and (phrase := BorderlessTableExtractor._phrase_repeated(line, len(years)))
            ]
            repeated_phrases = list(dict.fromkeys(repeated_phrases))
            if (
                len(repeated_phrases) == measure_count
                and all(len(_WORD.findall(phrase)) >= 2 for phrase in repeated_phrases)
                and any(left.casefold() in right.casefold() for left in repeated_phrases for right in repeated_phrases if left != right)
            ):
                return [phrase for _ in years for phrase in repeated_phrases]
        # Reassemble full-width tiers without propagating a nearby '%' across
        # the table. E.g. 'Gross profit ...' / 'profit margin ...' are separate
        # fragments in each numeric column, not global percentage declarations.
        tiers = [_WORD.findall(line) for line in context_lines if not line.startswith("(")
                 and not re.fullmatch(r"(?:%\s*of\s*)+", line, re.I)]
        tiers = [words for words in tiers if len(words) == width and len({w.casefold() for w in words}) < width]
        if len(tiers) >= 2:
            return [" ".join(dict.fromkeys(words[i] for words in tiers)) for i in range(width)]
        for line in reversed(context_lines):
            if line.startswith("("):
                continue
            words = _WORD.findall(line)
            if len(words) == width and len({word.casefold() for word in words}) < len(words):
                # This is a confirmed Amount/% structure: repeated '% of'
                # fragments and explicitly labelled Amount columns. A general
                # '(except percentages)' unit note is NOT column evidence.
                prefix_count = max((len(re.findall(r"%\s*of\b", candidate, re.I)) for candidate in context_lines), default=0)
                if (years and width == 2*len(years) and prefix_count == len(years)
                        and all(words[i].casefold() in {"amount", "value"} for i in range(0, width, 2))):
                    words = [word if i % 2 == 0 or word.startswith("%") else f"% of {word}" for i, word in enumerate(words)]
                return words
        # An explicit row of per-column units is sufficient even when semantic
        # header fragments cannot be safely reassembled.
        for line in context_lines:
            unit_cells = re.findall(r"\((?:RMB|CNY|USD|HKD|EUR|GBP|%|％)\)", line, re.I)
            if len(unit_cells) == width and "".join(line.split()) == "".join(unit_cells):
                return ["%" if "%" in cell or "％" in cell else "Amount" for cell in unit_cells]
        # A stub heading may share the leaf baseline. Require the same
        # distinct fields under every period, with no competing reading.
        if len(years) >= 2 and width % len(years) == 0 and width > len(years):
            size = width // len(years)
            candidates = set()
            for line in context_lines:
                tokens = line.split()
                if len(tokens) <= width:
                    continue
                tail = tokens[-width:]
                if (tail == tail[:size] * len(years)
                        and len({word.casefold() for word in tail}) == size
                        and all(re.fullmatch(r"[^\W\d_][^\W\d_/-]*", word) for word in tail)):
                    candidates.add(tuple(tail))
            if len(candidates) == 1:
                return list(candidates.pop())
        return [f"column_{index + 2}" for index in range(width)]

    @staticmethod
    def _phrase_repeated(line: str, repeats: int) -> str | None:
        words = _WORD.findall(line)
        if repeats < 2 or not words or len(words) % repeats:
            return None
        size = len(words) // repeats
        chunks = [words[index * size : (index + 1) * size] for index in range(repeats)]
        if any([word.casefold() for word in chunk] != [word.casefold() for word in chunks[0]] for chunk in chunks[1:]):
            return None
        return " ".join(chunks[0])

    @staticmethod
    def _rows_with_sections(group: list[_CandidateRow], lines: list[str], width: int, *, alignments=None, header_index=None, sources=None, preserve_period_headers=False, anchors=None) -> list[tuple[list[str | None], list[str | None], bool]]:
        output: list[tuple[list[str | None], list[str | None], bool]] = []
        initial_context = lines[max(0, group[0].line_index - 5) : group[0].line_index]
        active_period = next((period for line in reversed(initial_context) if (period := BorderlessTableExtractor._period_from_line(line))), None)
        previous_index = group[0].line_index - 2
        # A first row can wrap before its numeric line. Preserve the bullet's
        # whole label and its preceding parent header (including wrapped 'for'
        # / 'related to' qualifiers), rather than losing both during grouping.
        prefix = lines[(header_index + 1 if header_index is not None else max(0, group[0].line_index - 5)):group[0].line_index]
        marker = next((i for i in range(len(prefix)-1, -1, -1)
                       if re.match(r"^[–—•-]\s+", prefix[i])), None)
        first_prefix = ""
        first = group[0]
        first_section = False
        if (sources and first.boxes and header_index is not None and len(prefix) >= 2
                and marker is None and not re.match(r"^[–—•-]\s+", lines[first.line_index])):
            above, last, row_line = sources[first.line_index-2:first.line_index+1]
            if (last.spans and row_line.spans and last.bottom is not None and row_line.top is not None
                    and last.top is not None and 0 <= row_line.top-last.bottom <= (last.bottom-last.top)*.65
                    and last.spans[-1][3] < first.boxes[0][0] and not last.text.endswith(".")
                    and abs(row_line.spans[0][2]-last.spans[0][2]) < 2):
                if is_wrapped_label(above, last, first.boxes):
                    first_prefix = " ".join(prefix[-2:])
                elif (above.spans and above.spans[-1][3] > first.boxes[0][0]
                      and not last.text.startswith("(") and row_line.text[0].isupper()):
                    first_section = True
        if marker is not None or re.match(r"^[–—•-]\s+", lines[group[0].line_index]):
            if marker is not None:
                first_prefix = " ".join(prefix[marker:])
            parent_lines = []
            for line in reversed(prefix[:marker] if marker is not None else prefix):
                if (not line.strip() or re.search(r"(?i)\d|audited|unaudited|RMB|USD|HKD|CNY|thousands?|millions?|^\(|%", line)
                        or len(line) > 100):
                    break
                parent_lines.insert(0, line.strip())
            if parent_lines:
                output.append(([" ".join(parent_lines).rstrip(":"), *([None] * width)], [None] * (width + 1), False))
        for row in group:
            if preserve_period_headers and sources and anchors:
                # Unlabelled subtotal rows are real source content. Keep their
                # empty label and geometry-bound cells, without inventing a
                # metric or adding them to analytical observations.
                for index in range(previous_index+1,row.line_index):
                    if header_index is not None and index <= header_index:
                        continue
                    line = sources[index]
                    matches = list(_VALUE.finditer(line.text))
                    if (len(matches)==width and not line.text[:matches[0].start()].strip()
                            and not line.text[matches[-1].end():].strip()
                            and all(not line.text[a.end():b.start()].strip() for a,b in zip(matches,matches[1:]))):
                        boxes = [line.bounds(m.start(),m.end()) for m in matches]
                        if all(boxes) and (cells := align_sparse_values([m[0] for m in matches],boxes,anchors,width)) is not None:
                            output.append((['',*cells],[None]*(width+1),False))
            between = [line.strip(" .:") for line in lines[previous_index + 1 : row.line_index] if line.strip(" .:")]
            period_updates = [period for line in between if (period := BorderlessTableExtractor._period_from_line(line))]
            if period_updates:
                active_period = period_updates[-1]
                if preserve_period_headers:
                    for line in between:
                        if BorderlessTableExtractor._period_from_line(line):
                            output.append(([line, *([None] * width)], [None] * (width + 1), False))
            between = [line for line in between if not BorderlessTableExtractor._period_from_line(line)
                       and sum(bool(re.search(r"\d", m.group())) for m in _VALUE.finditer(line)) < 2]
            label = row.label
            wrapped = BorderlessTableExtractor._parenthetical_label(lines, row.line_index, label)
            if wrapped:
                label = wrapped
            elif row is group[0] and first_prefix:
                label = re.sub(r"^[–—•-]\s+", "", first_prefix) + " " + label
            elif (between and sources and row.line_index > 0
                  and between[-1] == lines[row.line_index-1].strip(" .:")
                  and is_wrapped_label(sources[row.line_index-1], sources[row.line_index], row.boxes)):
                label = between.pop() + " " + label
                for section in between:
                    if len(section) <= 80 and len(re.findall(r"[A-Za-z]", section)) >= 2:
                        output.append(([section, *([None] * width)], [None] * (width + 1), False))
            elif (between and label[:1].islower()
                  and not (row is first and re.match(r"^[–—•-]\s+", lines[row.line_index]))):
                label = " ".join([*between, label])
            elif between and (previous_index >= group[0].line_index
                              or (preserve_period_headers or first_section) and row is group[0]):
                for section in between:
                    if (len(section) <= 80 and len(re.findall(r"[A-Za-z]", section)) >= 2
                            and not re.search(r'(?i)\d|RMB|USD|HKD|CNY|thousands?|millions?|audited|^\(',section)):
                        output.append(([section, *([None] * width)], [None] * (width + 1), False))
            values: list[str | None] = [*row.values[:width], *([None] * max(0, width - len(row.values)))]
            if alignments and alignments.get(row.line_index) is not None:
                values = alignments[row.line_index]
            row_periods = [None, *([active_period] * width)] if active_period else [None] * (width + 1)
            ambiguous = bool(alignments is not None and row.line_index in alignments and alignments[row.line_index] is None)
            output.append(([label, *values], row_periods, ambiguous))
            previous_index = row.line_index
        if preserve_period_headers and sources and anchors:
            # The final unlabelled subtotal has no following named row to
            # trigger the between-row retention above. Require close source
            # geometry and exact column alignment before extending the grid.
            for index in range(previous_index+1,min(len(sources),previous_index+3)):
                line = sources[index]
                matches = list(_VALUE.finditer(line.text))
                if (len(matches)!=width or line.text[:matches[0].start()].strip()
                        or line.text[matches[-1].end():].strip()
                        or any(line.text[a.end():b.start()].strip() for a,b in zip(matches,matches[1:]))):
                    break
                prior = sources[previous_index]
                if line.top is None or prior.bottom is None or not 0 <= line.top-prior.bottom <= 20:
                    break
                boxes = [line.bounds(m.start(),m.end()) for m in matches]
                cells = align_sparse_values([m[0] for m in matches],boxes,anchors,width) if all(boxes) else None
                if cells is None:
                    break
                output.append((['',*cells],[None]*(width+1),False))
                previous_index = index
        return output

    @staticmethod
    def _parenthetical_label(lines: list[str], index: int, label: str) -> str | None:
        """Join a demonstrably open parenthetical label, never adjacent prose."""
        balance = label.count(")") - label.count("(")
        if balance <= 0:
            return None
        parts = [label]
        for i in range(index - 1, max(-1, index - 12), -1):
            line = lines[i].strip()
            if not line or len(line) > 110 or BorderlessTableExtractor._parse_row(i, line):
                return None
            parts.insert(0, line)
            balance += line.count(")") - line.count("(")
            if balance <= 0:
                if balance != 0:
                    return None
                # A parenthetical qualifier may follow the main label on its
                # own line. Keep that exact source label as well.
                if i > 0:
                    prefix = lines[i-1].strip()
                    if (prefix and len(prefix) < 90 and not re.search(r"\d|[():.]", prefix)
                            and not BorderlessTableExtractor._parse_row(i-1, prefix)):
                        parts.insert(0, prefix)
                return " ".join(parts)
        return None

    @staticmethod
    def _period_from_line(line: str) -> str | None:
        years = _YEAR.findall(line)
        if len(years) != 1:
            return None
        lowered = line.casefold()
        year = years[0]
        if re.search(r"year\s*ended", lowered):
            return f"FY{year}"
        if month_match := re.search(MONTH_DURATION + r"\s*ended", lowered):
            label = f"{month_count(month_match.group(1))}M"
            return f"{label}{year}"
        if re.search(r"as\s+(?:of|at)", lowered):
            formatted = format_period_label(line, is_balance_sheet=True)
            # A bare year is insufficient for a point-in-time label. Preserve
            # uncertainty instead of turning it into an FY period downstream.
            return formatted if re.search(r"\b\d{1,2}\s+[A-Za-z]{3}\s+20\d{2}\*?$", formatted) else None
        return None

    @staticmethod
    def _defaults(context: str) -> tuple[str | None, float | None, str | None, str | None]:
        defaults = infer_unit_defaults(context)
        return defaults.unit, defaults.scale, defaults.currency, defaults.raw_unit

    @staticmethod
    def _context_label(lines: list[str], header_index: int) -> str | None:
        candidates: list[str] = []
        for raw in reversed(lines[max(0, header_index - 24) : header_index]):
            candidate = raw.strip(" .:;()")
            lowered = candidate.casefold()
            if not candidate or len(candidate) > 100 or candidate.endswith("."):
                continue
            if re.search(r"year\s*ended|months?\s*ended|as\s*(?:of|at)|^ended\b|^(?:" + MONTH_DURATION + r")$", lowered):
                continue
            if sum(bool(re.search(r"\d", m.group())) for m in _VALUE.finditer(candidate)) >= 2:
                continue
            if len(re.findall(r"[A-Za-z]", candidate)) < 2:
                continue
            candidates.append(candidate)
        for candidate in candidates:
            words = candidate.split()
            heading_case = bool(words) and all(w[:1].isupper() or w.casefold() in {"and", "of", "the", "by", "in", "for", "to", "&"} for w in words)
            if candidate.isupper() or heading_case:
                return candidate
        # A non-heading fragment is still useful as an internal semantic
        # boundary between adjacent tables. Presentation decides separately
        # whether it is suitable for a user-facing title.
        return candidates[0] if candidates else None
