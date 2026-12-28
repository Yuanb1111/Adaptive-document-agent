"""Check a printed comparison row against the page and its extraction snapshots."""
import re

from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol
from adaptive_document_agent.services.relation_spans import keys


def _printed_cells(table, cells):
    """The raw grid may include headers and numbered annotations on the row name."""
    if not table.raw_cells:
        return cells
    label = " ".join(cells[0].split())
    pattern = re.compile(re.escape(label) + r"(?:\s*\(\d+\))?")
    matches = [r for r in table.raw_cells if r and r[0] and pattern.fullmatch(" ".join(r[0].split()))
               and any(r[1:])]
    if len(matches) != 1 or matches[0][1:] != cells[1:]:
        raise ValueError("The printed row is missing, ambiguous or differs from the original cells")
    return matches[0]


def _wrapped_line(page, source, printed):
    """Only the label may wrap. The last line must coincide with the extracted body."""
    if not all(printed) or not source.raw_body_lines:
        raise ValueError("Missing original comparison row")
    label = r"(?:[ \t]+|[ \t]*\r?\n[ \t]*)".join(
        re.escape(word) for word in printed[0].split())
    amounts = r"[ \t]+".join(re.escape(value) for value in printed[1:])
    hits = list(re.finditer(rf"^[ \t]*{label}[ \t]+{amounts}[ \t]*\r?$", page.text, re.M))
    if len(hits) != 1:
        raise ValueError("Missing or ambiguous original row with all its printed levels")
    match, = hits
    last = match[0].splitlines()[-1].split()
    headers = " ".join(" ".join(source.raw_header_lines).split())
    before = page.text[:match.end()-len(match[0].splitlines()[-1])]
    if (sum(line.split() == last for line in source.raw_body_lines) != 1
            or not headers or not " ".join(before.split()).endswith(headers)):
        raise ValueError("The comparison row and its local header must agree with the original page")


def _body_row(page, table, printed):
    """A label in the table body can occupy multiple lines above its complete amount line."""
    def compact(lines):
        return "\n".join(" ".join(line.split()) for line in lines if line.strip())
    body = compact(table.raw_body_lines)
    header = compact(table.raw_header_lines)
    if (not body or not header or not all(printed)
            or compact(page.text.splitlines()).count(header + "\n" + body) != 1):
        raise ValueError("Missing the complete original table on its cited page")
    label = r"[ \n]".join(map(re.escape, printed[0].split()))
    amounts = re.escape(" ".join(printed[1:]))
    if len(re.findall(rf"^{label} {amounts}$", body, re.M)) != 1:
        raise ValueError("The entire row must be uniquely identifiable inside the original table")


def _literal_line(page, source, printed):
    """Match the entire row. A dot leader may only separate its label from its first value."""
    label = ' '.join(printed[0].split())
    values = ' '.join(' '.join(cell or '' for cell in printed[1:]).split())
    pattern = re.compile(re.escape(label) + r' (?:(?:\. ){3,})?' + re.escape(values))
    def matches(lines):
        return [line for raw in lines if pattern.fullmatch(line := ' '.join(raw.split()))]
    hits = matches(page.text.splitlines())
    if len(hits) != 1:
        return False
    if source.raw_body_lines:
        return hits == matches(source.raw_body_lines)
    return hits == [label + ' ' + values]


def verify_printed_row(page, table, index, *, wrapped=False, full_table=False):
    """Keep raw and reconstructed cells, dates and labels on one physical source row."""
    copies = [table]
    if getattr(page, "raw_tables", ()):
        raw = [t for t in page.raw_tables if t.table_id == table.table_id]
        if len(raw) != 1:
            raise ValueError("Missing or ambiguous original comparison table")
        copies.extend(raw)
    for source in copies:
        if (source.page != page.page_number or not 0 <= index < len(source.rows)
                or source.column_periods != table.column_periods
                or source.column_types != table.column_types or source.column_scales != table.column_scales
                or source.column_currencies != table.column_currencies):
            raise ValueError("Comparison table page, periods or units have changed")
        row = source.rows[index]
        cells = row.cells
        if (row.page != source.page or row.alignment_status != "resolved" or row.is_section_header
                or cells != table.rows[index].cells or not cells or not cells[0]
                or len(cells) != len(source.column_periods)
                or row.column_periods and (len(row.column_periods) != len(cells)
                    or any(p and p != source.column_periods[i] for i, p in enumerate(row.column_periods)))):
            raise ValueError("The comparison row cannot be located in the original table")
        printed = _printed_cells(source, cells)
        if full_table:
            _body_row(page, source, printed)
            continue
        if wrapped:
            _wrapped_line(page, source, printed)
            continue
        if not _literal_line(page, source, printed):
            raise ValueError("Missing or ambiguous literal comparison row on the cited page")


def verify_source_cell(row, pages, *, wrapped=False, full_table=False):
    """When the document is present, a stored cell witness cannot supersede the table."""
    if not any(hasattr(page, "tables") for page in pages):
        return
    proof, = row.evidence
    matches = [(p, t) for p in pages if p.page_number == proof.page
               for t in getattr(p, "tables", ()) if t.table_id == row.table_id]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous source table for the reported endpoint")
    page, table = matches[0]
    verify_printed_row(page, table, row.row_id, wrapped=wrapped, full_table=full_table)
    cells, column = table.rows[row.row_id].cells, row.column_id
    types = {"amount", "ratio"} if row.unit == "multiple" else {"amount"}
    if (not 0 < column < len(cells) or keys(cells[0]) != keys(row.metric_original)
            or cells[column] != row.raw_value or table.column_periods[column] != row.period
            or any(fields and len(fields) != len(cells) for fields in
                   (table.column_types, table.column_scales, table.column_currencies))
            or table.column_types and table.column_types[column] not in types
            or table.column_scales and table.column_scales[column] not in (None, row.unit_scale)
            or table.column_currencies and table.column_currencies[column] and (
                not row.currency or normalize_currency_symbol(table.column_currencies[column])
                != normalize_currency_symbol(row.currency))):
        raise ValueError("Reported level disagrees with its physical column")
