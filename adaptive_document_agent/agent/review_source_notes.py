"""Publish independently requested counterevidence from a page's own original sources."""
import re
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from adaptive_document_agent.services.source_amount_literal import source_amount_literal
from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol


class ReviewCell(BaseModel):
    model_config = ConfigDict(extra='forbid')
    row_label: str = Field(min_length=1, max_length=160)
    period: str = Field(min_length=1, max_length=80,
        description='Only the exact period key of the column. Do not append the unit, measure or denominator.')
    raw_value: str = Field(min_length=1, max_length=60)


class ReviewSourceNote(BaseModel):
    model_config = ConfigDict(extra='forbid')
    page: int = Field(ge=1)
    sentence: str = Field(min_length=12, max_length=1800,
        description='One complete verbatim source sentence. For table cells use the preceding sentence defining the table population.')
    cells: list[ReviewCell] = Field(default_factory=list, max_length=4)
    replaces: str | None = Field(default=None, min_length=12, max_length=720,
        description='When a visible source-attributed sentence is materially misleading, copy that complete sentence exactly to replace it with this original quotation. Otherwise null.')


def original_sentence(page_text, sentence, *, table_intro=False, list_intro=False):
    """Require a whole, unique sentence. Only physical line wrapping may differ."""
    text = ' '.join(sentence.split())
    ending = r'.+(?:[.!?]|[:：][—–]?)' if table_intro or list_intro else r'.+[.!?]'
    if not re.fullmatch(ending, text) or re.search(r'[.!?]\s+[A-Z]', text):
        raise ValueError('A source note needs one complete sentence.')
    starts = []
    paragraphs = re.split(r'\n\s*\n', page_text)
    for i, paragraph in enumerate(paragraphs):
        paragraph = ' '.join(paragraph.split())
        # A standalone numbered footnote can start a whole source sentence.
        # Do not strip an inline list marker or a number in the cited text.
        if (not table_intro and text.endswith(('.', '!', '?')) and i
                and re.fullmatch(r'Notes?[:：]', paragraphs[i-1].strip(), re.I)
                and re.match(r'^\([1-9]\d{0,2}\) ' + re.escape(text) + r'(?= |$)', paragraph)):
            starts.append(0)
        starts.extend(m.start() for m in re.finditer(r'(?:^|(?<=[.!?]) )' + re.escape(text) + r'(?= |$)', paragraph))
    if len(starts) != 1:
        raise ValueError('The complete source sentence must occur once on its cited page.')
    if list_intro and not table_intro and not text.endswith(('.', '!', '?')):
        # A reviewer may request the issuer's verbatim assertion immediately
        # preceding a list. Never accept a colon inside a paragraph or table.
        if not (text.endswith((':', '：')) and any(
            ' '.join(before.split()).endswith(text) and re.match(r'^\s*[•●▪]\s+\S', after)
            for before, after in zip(paragraphs, paragraphs[1:]))):
            raise ValueError('A source note needs one complete sentence.')
    return text


def _category_cell(o, label, table, page_number):
    """A category row and a measure column must both identify the same cell."""
    j = o.column_id
    return (o.dimensions.get('category') == label and o.category_dimensions.get('category') == label
            and j is not None and 0 < j < len(table.headers) and table.headers[j] == o.metric_original
            and any(e.page == page_number and e.table_id == table.table_id and e.text == o.raw_value
                    and e.row_label == label and e.column_label == o.metric_original for e in o.evidence))


def _section_category_cell(o, label, table, page):
    """A dated row can carry a literal category under a separate section metric."""
    from .cited_table_coordinates import _row_quoted
    i, j = o.row_id, o.column_id
    if (not label or label == o.metric_original or not o.metric_original
            or getattr(o, 'parent_section', None) != o.metric_original
            or o.dimensions.get('category') != label or o.category_dimensions.get('category') != label
            or i is None or not 0 < i < len(table.rows)
            or j is None or not 0 < j < min(len(table.headers), len(table.column_periods))
            or not o.period or table.column_periods[j] != o.period):
        return False
    row = table.rows[i]
    if (row.page != page.page_number or not row.cells or row.cells[0] != label
            or j >= len(row.cells) or row.cells[j] != o.raw_value
            or table.raw_cells.count(row.cells) != 1):
        return False
    # Do not promote a similar name or a value alone to a row match. Require
    # the preceding printed section and the entire ordered row in both views.
    parent = next((r for r in reversed(table.rows[:i]) if r.cells and r.cells[0]
                   and not any(r.cells[1:])), None)
    if not parent or parent.page != row.page or parent.cells[0] != o.metric_original:
        return False
    for lines in (table.raw_body_lines, page.text.splitlines()):
        matched = [k for k, line in enumerate(lines) if _row_quoted(row, [' '.join(line.split())])]
        if len(matched) != 1 or not any(' '.join(line.split()) == parent.cells[0]
                                        for line in lines[:matched[0]]):
            return False
    return any(e.page == page.page_number and e.table_id == table.table_id and e.text == o.raw_value
               and e.row_label == label and e.column_label == table.headers[j] for e in o.evidence)


def _section_label(table, row, label):
    """Check a disambiguating section against the actual adjacent printed rows."""
    section, sep, leaf = label.partition(' — ')
    if not sep:
        section, sep, leaf = label.partition(': ')
    if not sep or leaf != row.metric_original or row.row_id is None:
        return False
    lines = getattr(table, 'raw_body_lines', [])
    if len(lines) != len(table.rows) or not 0 <= row.row_id < len(lines):
        return False
    from .cited_table_coordinates import _row_quoted
    if not _row_quoted(table.rows[row.row_id], [' '.join(lines[row.row_id].split())]):
        return False
    headers = getattr(table, 'raw_header_lines', [])
    for line in reversed([*headers[-1:], *lines[:row.row_id]]):
        if line.strip().endswith(':'):
            return line.strip() == section + ':'
    return False


def _printed_percentage_panel(table, source):
    """Authenticate a single printed year tier and the complete grid under its own title."""
    title = getattr(table, 'table_title', None)
    if (not title or getattr(table, 'source_layout_status', '') != 'checked'
            or title not in table.raw_context_lines or source.count(title) != 1
            or len(table.raw_header_cells) != 1 or len(table.raw_header_lines) != 1
            or table.raw_header_spans or not table.rows or len(table.raw_cells) != len(table.rows)):
        return False
    header, = table.raw_header_cells
    if (len(header) < 4 or header[0] or header[1:] != table.column_periods[1:]
            or len(set(header[1:])) != len(header)-1
            or not all(re.fullmatch(r'(?:19|20)\d{2}E?', value or '', re.I) for value in header[1:])
            or ' '.join(header[1:]) != ' '.join(table.raw_header_lines[0].split())):
        return False
    interval = re.search(re.escape(header[1]) + r'[-–—]' + re.escape(header[-1]) + r'$', title)
    if (not interval or not table.context_label
            or title[:interval.start()].strip(" ,，:-") != table.context_label):
        return False
    body = []
    for raw, row in zip(table.raw_cells, table.rows):
        if (row.cells != raw or len(raw) != len(header) or not raw[0]
                or row.page != table.page or row.alignment_status != 'resolved'
                or any(not re.fullmatch(r'[+-]?\d+(?:\.\d+)?%|[–—-]|N/A', cell or '') for cell in raw[1:])):
            return False
        body.append(' '.join(raw))
    if body != [' '.join(line.split()) for line in table.raw_body_lines]:
        return False
    literal = ' '.join([*header[1:], *body])
    between, found, _ = source.partition(title)[2].partition(literal)
    return bool(found and source.count(literal) == 1 and len(between) <= 650
                and not re.search(r'[.!?]\s+[A-Z]', between)
                and ' '.join(header[1:]) not in between)


def _qualified_row(observation, label, table, page):
    """Resolve a printed row plus its specific measure, never a suffix alone."""
    from .appendix_review_context import original_header_grid
    i, j = observation.row_id, observation.column_id
    if (getattr(table, 'source_layout_status', '') != 'checked' or i is None or j is None
            or not 0 <= i < len(table.rows) or not 0 < j < min(len(table.headers), len(table.column_types))
            or not table.rows[i].cells or not (row := table.rows[i].cells[0])
            or table.raw_cells.count(table.rows[i].cells) != 1):
        return None
    source = ' '.join(page.text.split())
    literal = ' '.join(' '.join(v for v in table.rows[i].cells if v).split())
    panel = _printed_percentage_panel(table, source)
    if (not literal or source.count(literal) != 1 or not (panel or original_header_grid(table, source))
            or ' '.join(' '.join(table.raw_body_lines).split()).count(literal) != 1
            or not any(e.page == page.page_number and e.table_id == table.table_id
                       and e.row_label == row and e.column_label == table.headers[j]
                       and e.text == observation.raw_value for e in observation.evidence)):
        return None
    if (table.column_types[j] == 'percentage' and observation.metric_original == row + ' %'
            and table.headers[j] == f'{observation.period} %'
            and (any(j < len(tier) and tier[j] == '%' for tier in table.raw_header_cells)
                 or (panel and observation.raw_value.endswith('%')
                     and observation.dimensions.get('table_context') == table.context_label))
            and label in {row, row + ' %', row + ' — %', row + ' (%)'}):
        return row
    if _category_cell(observation, row, table, page.page_number):
        title = f'{row} — {observation.metric_original}'
        if label in {row, title} or (observation.raw_unit and label == f'{title} ({observation.raw_unit})'):
            return row
    return None


def _share_column(o, period, label, table, page):
    """Check an annotated period against the printed measure, total and percentage."""
    if ' (% of total ' not in period.casefold():
        return False
    i, j = o.row_id, o.column_id
    if (o.unit != 'percent' or not o.period or i is None or j is None or j < 2
            or not _qualified_row(o, label, table, page) or not _cell_literal(o, table, j)
            or j >= len(table.column_periods) or not any(tier[j-1] == table.headers[j-1]
                                                          for tier in table.raw_header_cells if len(tier) > j)
            or not table.headers[j-1] or table.column_periods[j-1] != o.period
            or table.column_types[j-1] != 'amount'
            or period.casefold() != f'{o.period} (% of total {table.headers[j-1]})'.casefold()
            or not any(0 < a <= j-1 < j <= b and 0 <= h < len(table.raw_header_cells)
                       and table.raw_header_cells[h][a] == o.period for h, a, b in table.raw_header_spans)):
        return False
    totals = [r for r in table.rows if r.cells and (r.cells[0] or '').casefold() == 'total']
    if len(totals) != 1 or totals[0].alignment_status != 'resolved' or totals[0].page != page.page_number:
        return False
    total = totals[0].cells
    if (len(total) <= j or len(table.rows[i].cells) <= j or table.raw_cells.count(total) != 1
            or not all(total) or ' '.join(page.text.split()).count(' '.join(total)) != 1
            or not re.fullmatch(r'100(?:\.0+)?%?', total[j])):
        return False
    numer, denom = table.rows[i].cells[j-1], total[j-1]
    if not all(re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?', x or '') for x in (numer, denom)):
        return False
    amount, base = (Decimal(x.replace(',', '')) for x in (numer, denom))
    printed = Decimal(o.raw_value.rstrip('%'))
    tolerance = Decimal('0.5').scaleb(printed.as_tuple().exponent)
    return 0 <= amount <= base and base > 0 and abs(100 * amount / base - printed) < tolerance


def _section_row(page, sentence):
    """Identify a literal in-table heading and its immediately following complete row."""
    if not sentence.endswith((':', '：')) or re.search(r'[.!?]\s+[A-Z]', sentence):
        return None
    text = ' '.join(page.text.split())
    if text.count(sentence) != 1:
        return None
    matches = []
    for table in page.tables:
        for index, head in enumerate(table.rows[:-1]):
            if (not getattr(head, 'is_section_header', False) or not head.cells
                    or head.cells[0] != sentence or any(head.cells[1:])):
                continue
            row = table.rows[index+1]
            if (head.page != page.page_number or row.page != head.page
                    or head.alignment_status != 'resolved' or row.alignment_status != 'resolved'
                    or not row.cells or not row.cells[0] or not any(row.cells[1:])):
                continue
            cells = getattr(table, 'raw_cells', [])
            if cells.count(head.cells) != 1 or cells.count(row.cells) != 1:
                continue
            offset = cells.index(head.cells) + 1
            if offset >= len(cells) or cells[offset] != row.cells:
                continue
            full = ' '.join(' '.join(cell or '' for cell in row.cells).split())
            pair = sentence + ' ' + full
            # Require the full line starts on both source views, including
            # all wrapped lines. A suffix of prose or a subtotal is not a heading.
            for lines in (page.text.splitlines(), table.raw_body_lines):
                flat = '\n'.join(' '.join(line.split()) for line in lines if line.strip())
                if not re.search(r'(?m)^' + re.escape(pair).replace(r'\ ', r'\s+') + r'$', flat):
                    break
            else:
                matches.append((table, index+1))
    return matches[0] if len(matches) == 1 else None


def _table_cells(note, page, result, sentence, *, section=None):
    tables = [t for t in page.tables if t.rows]
    source = ' '.join(page.text.split())
    tail = source.partition(sentence)[2]
    scoped = [t for t in tables if sentence in ' '.join(' '.join(getattr(t,'raw_header_lines',[])).split())]
    if section:
        tables = [section[0]]
    elif scoped:
        tables = scoped
    elif len(tables) > 1 and sentence.endswith((':', '：')):
        # Separate panels can repeat both the year tier and the row names.
        # Bind the introduction to its immediate printed title before looking
        # at any values. Never choose the table by the requested number.
        tables = [t for t in tables if (t.raw_header_lines and t.raw_header_lines[0].endswith(':')
                  and sentence.endswith(' ' + t.raw_header_lines[0])) or (
                  _printed_percentage_panel(t, source) and tail.startswith(' ' + t.table_title + ' '))]
    if len(tables) != 1:
        raise ValueError('A cited table note must identify one original table.')
    table, = tables
    if _printed_percentage_panel(table, source) and not (
            sentence.endswith((':', '：')) and tail.startswith(' ' + table.table_title + ' ')):
        raise ValueError('A chart note must introduce its own printed panel.')
    first_label = table.rows[0].cells[0]
    prefix, found, _ = tail.partition(first_label) if first_label else ('', '', '')
    if not section and (not found or len(prefix) > 650 or re.search(r'[.!?]\s+[A-Z]', prefix)):
        raise ValueError('A table note needs its own immediately preceding source definition.')
    selected = []
    for cell in note.cells:
        label = cell.row_label
        if any(label in line for line in getattr(table,'raw_body_lines',[])):
            label = re.sub(r'\(\d+\)$', '', label).rstrip()
        rows = [o for o in result.observations if o.table_id == table.table_id
                and (not section or o.row_id == section[1])
                and o.raw_value == cell.raw_value
                and (o.metric_original == label or _section_label(table, o, label)
                     or _category_cell(o, label, table, page.page_number)
                     or _section_category_cell(o, label, table, page)
                     or _qualified_row(o, label, table, page))
                and o.validation_status == 'valid' and any(e.page == page.page_number
                    and e.table_id == table.table_id and e.text == cell.raw_value for e in o.evidence)
                and (_same_period(o, cell.period, page)
                     or _share_column(o, cell.period, label, table, page))]
        if len(rows) != 1:
            raise ValueError('A review cell must identify one original observation.')
        o, = rows
        qualified = _qualified_row(o, label, table, page)
        if o.unit == 'count' and not qualified:
            raise ValueError('A count requires its own printed measure and source unit.')
        if _section_label(table, o, label):
            label = o.metric_original
        else:
            label = qualified or label
        i, j = o.row_id, o.column_id
        if (i is None or j is None or not 0 <= i < len(table.rows) or not 0 < j < len(table.rows[i].cells)
                or table.rows[i].alignment_status != 'resolved' or table.rows[i].cells[0] != label
                or table.rows[i].cells[j] != cell.raw_value or j >= len(table.column_periods)
                or table.column_periods[j] != o.period or not _cell_literal(o, table, j)):
            raise ValueError('A review cell must bind to its original row, dated column and unit.')
        selected.append(o)
    if len({o.id for o in selected}) != len(selected):
        raise ValueError('Duplicate source cells in a review note.')
    return selected


def _same_period(observation, period, page):
    if observation.period == period:
        return True
    if (re.fullmatch(r'(?:19|20)\d{2}', period) and observation.period == 'FY' + period
            and observation.period_type == 'fiscal_year' and observation.period_basis == 'FY'):
        table = next((t for t in page.tables if t.table_id == observation.table_id), None)
        return bool(table and any(re.search(r'\b' + period + r'\b', line) for line in table.raw_header_lines))
    from adaptive_document_agent.services.calendar_claims import literal_calendar_dates, bound_period_dates
    snapshot = re.fullmatch(r'as (?:of|at) (.+)', period, re.I)
    if snapshot and re.fullmatch(r'\d{4}-\d{2}-\d{2}', observation.period or ''):
        return (literal_calendar_dates(snapshot[1]) == {observation.period}
                and bound_period_dates(snapshot[1], [observation.period]) == observation.period)
    from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
    from adaptive_document_agent.validation.flow_date_notation import _column_closing
    match = re.fullmatch(r'(?:the )?(?:year|('+'|'.join(MONTH_COUNTS)+r'|1[0-2]|[1-9]) months?) ended (.+)', period, re.I)
    if not match or len(dates := literal_calendar_dates(match[2])) != 1:
        return False
    end, = dates
    duration = month_count(match[1].lower()) if match[1] else 'FY'
    label = ('FY' if duration == 'FY' else f'{duration}M') + end[:4]
    return observation.period == label and _column_closing(observation,duration,end[:4],{page.page_number:page},{}) == end


def _cell_literal(row, table, column):
    if (row.unit == row.unit_family == 'count' and not row.currency and row.raw_unit
            and column < min(len(table.column_types), len(table.column_scales), len(table.column_currencies))
            and table.column_types[column] == 'count' and not table.column_currencies[column]
            and row.value is not None and row.unit_scale == table.column_scales[column]
            and re.fullmatch(r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?', row.raw_value)):
        from adaptive_document_agent.extraction.source_measures import aligned_column_unit
        unit = aligned_column_unit(table, column)
        if (unit and unit.unit == 'count' and unit.raw_unit == row.raw_unit and unit.scale == row.unit_scale
                and Decimal(row.raw_value.replace(',', '')) * Decimal(str(unit.scale)) == Decimal(str(row.value))):
            return f'{row.raw_value} ({row.raw_unit})'
    if (row.unit == 'percent' and row.unit_family == 'percentage' and row.raw_unit == '%'
            and not row.currency and row.unit_scale == 1 and row.value is not None
            and column < min(len(table.column_types), len(table.column_scales), len(table.column_currencies))
            and table.column_types[column] == 'percentage' and table.column_scales[column] == 1
            and not table.column_currencies[column] and re.fullmatch(r'[+-]?\d+(?:\.\d+)?%?', row.raw_value)
            and Decimal(row.raw_value.rstrip('%')) == Decimal(str(row.value))):
        return row.raw_value.rstrip('%') + '%'
    if (column < len(table.column_currencies) and column < len(table.column_scales)
            and normalize_currency_symbol(table.column_currencies[column]) == normalize_currency_symbol(row.currency)
            and table.column_scales[column] == row.unit_scale and (amount := source_amount_literal(row))):
        return amount
    if (row.unit == row.unit_family == 'days' and not row.currency and row.unit_scale == 1
            and re.search(r'\bdays\b',row.metric_original,re.I) and re.fullmatch(r'\d{1,12}(?:\.\d+)?',row.raw_value)
            and float(row.raw_value) == row.value):
        return row.raw_value + ' days'
    return None


def render_source_note(note, result, allowed_pages):
    from .review_list_evidence import list_quote
    from .exhibit_quotations import dated_explanation
    if note.page not in allowed_pages:
        raise ValueError('A review note references a page outside this finding.')
    page = next(p for p in result.document.pages if p.page_number == note.page)
    sentence = ' '.join(note.sentence.split())
    if note.cells:
        from .review_table_rows import render_table_note
        if rendered := render_table_note(note, result):
            return rendered
    section = _section_row(page, sentence) if note.cells else None
    if not section:
        sentence = ((dated_explanation(page.text, note.sentence) if not note.cells else None)
                    or list_quote(note, result, allowed_pages) or original_sentence(
                        page.text, note.sentence, table_intro=bool(note.cells), list_intro=not note.cells))
    rows = _table_cells(note, page, result, sentence, section=section) if note.cells else []
    tables = {t.table_id:t for t in page.tables}
    facts = []
    for o, cell in zip(rows, note.cells, strict=True):
        table = tables[o.table_id]
        label = table.rows[o.row_id].cells[0]
        title = o.metric_original if label == o.metric_original else f'{label} — {o.metric_original}'
        if o.unit == 'percent' and o.metric_original == label + ' %':
            title = label
        if _section_category_cell(o, label, table, page):
            title = label
        if _section_label(table, o, cell.row_label):
            title = cell.row_label
        period = o.period if (re.fullmatch(r'(?:19|20)\d{2}', cell.period)
                              or o.unit == 'percent' and ' (% of total ' in cell.period.casefold()) else cell.period
        statuses = getattr(table, 'column_audit_statuses', [])
        if o.column_id < len(statuses) and statuses[o.column_id] == 'unaudited':
            period += ', unaudited'
        facts.append(f'{title} ({period}): {_cell_literal(o,table,o.column_id)}.')
    return ' '.join([f'The source states, “{sentence}”', *facts]), {o.id for o in rows}


def with_source_notes(parts, ids, notes, result, drivers, observations, *, bullet_rows=None, note_texts=None,
                      context_evidence=()):
    if not notes:
        return parts, ids
    pages = {q.page for driver in drivers for q in driver.proof_quotes}
    pages.update(q.page for q in context_evidence)
    pages.update(e.page for o in observations for e in o.evidence)
    parts, ids = list(parts), set(ids)
    bindings = [[] for _ in parts]
    rendered = []
    for raw in notes:
        note = ReviewSourceNote.model_validate(raw)
        text, cells = render_source_note(note, result, pages)
        if any(text in part for part in parts):
            raise ValueError('Duplicate source note on a finding.')
        if note.replaces:
            target = re.compile(r'(?:^|(?<=[.!?]) )' + re.escape(note.replaces) + r'(?= |$)')
            hits = [(i,m) for i,part in enumerate(parts) for m in target.finditer(part)]
            if len(hits) != 1 or not note.replaces.endswith(('.', '!', '?')):
                raise ValueError('The source correction must identify one complete displayed sentence.')
            i, match = hits[0]
            parts[i] = parts[i][:match.start()] + (' ' if match[0].startswith(' ') else '') + text + parts[i][match.end():]
        elif len(parts) >= 4:
            i = len(parts)-1
            parts[i] += ' ' + text
        else:
            i = len(parts)
            parts.append(text)
            bindings.append([])
        bindings[i] = sorted(set(bindings[i]) | cells)
        ids.update(cells)
        rendered.append(text)
    if any(not any(text in part for part in parts) for text in rendered):
        raise ValueError('A source correction removed an earlier source disclosure.')
    if len(ids) > 40:
        raise ValueError('The cited source cells exceed the slide observation limit.')
    if bullet_rows is not None:
        bullet_rows.extend(bindings)
    if note_texts is not None:
        note_texts.extend(rendered)
    return parts, ids


def direction_copy(slide, plan, result, *, checked_context=None):
    """Keep analytic prose separate from verbatim disclosures and their dated cells.

    The same bullet can carry different measures. Rebuild each source note and
    require its exact text, position and cell IDs before isolating its quotation.
    Any remaining authored comparison still goes to the direction validator.
    """
    from .retained_analysis import selected_record
    from .retained_page_sources import bound_authored_context
    from .exhibit_quotations import publication_notes

    if (len(slide.insight_ids) != 1 or len(slide.bullets) != len(slide.bullet_observation_ids)
            or not any('The source states, “' in part for part in slide.bullets)):
        return slide.bullets
    record = selected_record(result) or {}
    notes = publication_notes(record, slide.insight_ids[0])
    if not notes:
        return slide.bullets
    context = bound_authored_context(result, plan) if checked_context is None else checked_context
    bound = context.get(slide.id)
    if not bound or slide.bullets[1:1+len(bound.reported_paragraphs)] != bound.reported_paragraphs:
        return slide.bullets
    copy = list(slide.bullets)
    cells = {}
    for raw in notes:
        note = ReviewSourceNote.model_validate(raw)
        text, ids = render_source_note(note, result, set(slide.source_pages))
        matches = [i for i, part in enumerate(bound.reported_paragraphs, 1) if text in part]
        if len(matches) != 1 or copy[matches[0]].count(text) != 1:
            return slide.bullets
        index = matches[0]
        cells.setdefault(index, set()).update(ids)
        copy[index] = copy[index].replace(text, ' ').strip()
    if any(set(slide.bullet_observation_ids[i]) != ids for i, ids in cells.items()):
        return slide.bullets
    return copy


def revised_source_notes(notes, parts):
    """Carry previously verified disclosures across an independently rewritten page.

    Only callers that have matched the old notes to the published copy may
    retire a replacement. The new text must still pass with_source_notes and
    independent source review, including the original quotation and cells.
    """
    revised = []
    for raw in notes:
        note = ReviewSourceNote.model_validate(raw)
        target = note.replaces
        if target and not any(target in part for part in parts):
            # A near match is not proof of removal. Fail closed on changes
            # limited to case, whitespace or terminal punctuation.
            needle = ' '.join(target[:-1].casefold().split())
            if any(needle in ' '.join(part.casefold().split()) for part in parts):
                raise ValueError('The source correction must identify one complete displayed sentence.')
            note = note.model_copy(update={'replaces': None})
        revised.append(note.model_dump(exclude_none=True))
    return revised


def source_note_base(page, insight, primary, context, result, *, protected_notes=()):
    """Rebuild exactly the reader-facing paragraphs before any review edits."""
    from .retained_page_sources import page_bindings
    from .chart_publication import bound_reader_copy

    _, message, ids, parts = page_bindings(page, insight, primary, context, result, with_source_context=True)
    rows = [o for o in result.observations if o.id in ids]
    message, parts, ids = bound_reader_copy(message, parts, page.source_context, rows, context['source_rows'],
                                            result, protected_notes=protected_notes)
    return message, parts, ids, rows


def apply_review_notes(result, review):
    """Attach validated evidence to exact rejected findings, then require a new review."""
    import json
    from copy import deepcopy
    from .review_note_order import covered_replacement, reviewed_replacement, source_order
    from .review_list_evidence import expand_request
    from adaptive_document_agent.models import ValidationIssue
    from adaptive_document_agent.services.presentation_editorial import stamp_editorial_review
    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
    from .retained_analysis import SELECTION_CODE, selected_record, RetainedAnalysisSelection, selection_context, findings
    from .retained_page_sources import bound_authored_context
    from .exhibit_quotations import authored_notes, publication_notes
    proposed = {v.slide_id: [n for n in [v.source_note, *(v.additional_source_notes or [])] if n]
                for v in review.verdicts if not v.accepted and not v.assurance_changes
                and (v.source_note or v.additional_source_notes)}
    from .review_table_rows import requested_table_notes
    cited = {s.id: set(s.source_pages) for s in result.presentation_plan.slides}
    for v in review.verdicts:
        if not v.accepted and not v.assurance_changes and v.table_cell_refs and v.slide_id in cited:
            if selected_notes := requested_table_notes(result, v.table_cell_refs, cited[v.slide_id]):
                proposed.setdefault(v.slide_id, []).extend(selected_notes)
    if not proposed:
        return False
    record = selected_record(result)
    if not record or not record.get('chart_interpretation'):
        return False
    bindings = bound_authored_context(result, result.presentation_plan)
    context = selection_context(result)
    selected = RetainedAnalysisSelection.model_validate(record['selection'])
    pages = {d.insight_id:d.page for d in selected.decisions if d.page}
    linked = findings(result, allow_new_copy=True)
    candidate = result.model_copy(deep=True)
    notes = dict(record.get('review_source_notes', {}))
    facts = deepcopy(record.get('fact_bindings', {}))
    page_text = {p.page_number: p.text for p in result.document.pages}
    verdicts = {v.slide_id:v for v in review.verdicts}
    added = set()
    located = {}
    for slide in candidate.presentation_plan.slides:
        if slide.id not in proposed or slide.id not in bindings or len(slide.insight_ids) != 1:
            continue
        owner, = slide.insight_ids
        existing = publication_notes(record, owner)
        authored_count = len(existing) - len(notes.get(owner, ()))
        page = pages[owner]
        insight, primary, _ = linked[owner]
        message, base, base_ids, rows = source_note_base(page, insight, primary, context, result,
                                                       protected_notes=existing)
        chosen = None
        original_count = authored_count
        retained = list(authored_notes(record, owner))
        accepted_proofs = page.context_evidence
        for note in proposed[slide.id]:
            if note.page not in slide.source_pages:
                continue
            data = note.model_dump(exclude_none=True)
            # A later reviewer may request the very same verbatim source
            # sentence in place of an inaccurate paraphrase. Move the original
            # disclosure only if its exact replacement also validates.
            prior = note.model_dump(exclude_none=True, exclude={'replaces'})
            proposed_notes = list(existing)
            proofs = list(accepted_proofs)
            replaced = reviewed_replacement(note, existing, authored_count,
                                             bindings[slide.id].reported_paragraphs)
            try:
                expanded = expand_request(result, note, existing, authored_count)
            except ValueError:
                continue
            remove = covered_replacement(note, existing, authored_count)
            if expanded:
                index, disclosure, continuation = expanded
                if index is None:
                    proposed_notes.append(disclosure)
                else:
                    proposed_notes[index] = disclosure
                proofs.extend(q for q in continuation if q not in proofs)
            elif not note.cells and note.sentence.rstrip().endswith((':', '：')):
                continue  # Never add a dangling list lead.
            elif replaced is not None:
                proposed_notes = replaced
            elif remove is not None:
                if sum(part.count(note.replaces) for part in bindings[slide.id].reported_paragraphs) != 1:
                    continue
                proposed_notes.pop(remove)
            elif note.replaces and prior in existing[authored_count:]:
                proposed_notes[existing.index(prior, authored_count)] = data
            elif data not in existing:
                proposed_notes.append(data)
            proposed_notes = source_order(proposed_notes, authored_count - int(remove is not None), page_text)
            if len(proposed_notes) > 6 or proposed_notes == existing:
                continue
            try:
                bullet_rows = []
                if len(proofs) > 8:
                    continue
                new_parts, ids = with_source_notes(base,base_ids,proposed_notes,result,
                    page.source_context,rows,bullet_rows=bullet_rows,context_evidence=proofs)
            except ValueError:
                continue
            chosen = new_parts, ids, bullet_rows
            accepted_proofs = proofs
            existing = proposed_notes
            if remove is not None:
                retained.pop(remove)
                authored_count -= 1
        if chosen is None:
            continue
        new_parts, ids, bullet_rows = chosen
        position = 1 + len(bindings[slide.id].reported_paragraphs)
        if 1 + len(new_parts) + len(slide.bullets[position:]) > 5:
            continue
        if accepted_proofs != page.context_evidence:
            located[owner] = {q.page for q in accepted_proofs if q not in page.context_evidence}
            page.context_evidence = accepted_proofs
        from .closing_comparison import bind_comparison, project_comparison
        if bind_comparison(candidate, slide, rows, verdicts[slide.id]):
            message, new_parts = project_comparison(candidate, rows, message, new_parts,
                                                    page.source_context, existing)
        elif message != slide.message:
            from .chart_series_context import reader_cash_use
            if reader_cash_use(slide.message, rows, context['source_rows'], candidate) != message:
                raise ValueError('Source notes cannot change an unrelated chart caption.')
        if message != slide.message:
            if slide.selection_reason == slide.message:
                slide.selection_reason = message
            for theme in candidate.presentation_plan.themes:
                if theme.id == slide.theme_id and theme.rationale == slide.message:
                    theme.rationale = message
            slide.message = message
        bullets = [message,*new_parts,*slide.bullets[position:]]
        slide.bullets = bullets
        slide.bullet_observation_ids = [sorted(base_ids),*bullet_rows,*slide.bullet_observation_ids[position:]]
        slide.observation_ids = sorted(ids)
        slide.source_pages = sorted(set(slide.source_pages) | located.get(owner, set()))
        for theme in candidate.presentation_plan.themes:
            if theme.id == slide.theme_id:
                theme.observation_ids = sorted(set(theme.observation_ids) | ids)
                theme.source_pages = sorted(set(theme.source_pages) | located.get(owner, set()))
        if authored_count != original_count:
            # The prior selection and reviewer instruction remain in the audit.
            # Only the new, unapproved candidate changes its quotation list.
            author = facts[owner]['authorship']
            author['quotations'] = [author['quotations'][i] for i in retained]
        notes[owner] = existing[authored_count:]
        added.add(slide.id)
    if not added:
        return False
    if located:
        from .review_located_pages import keep_used_review_pages
        from .retained_analysis import fingerprint
        record = dict(record)
        keep_used_review_pages(result, context, record, {k:pages[k] for k in located}, located)
        record.update(input_fingerprint=fingerprint(context),
                      selection=selected.model_dump(mode='json', exclude_none=True))
    candidate.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, stage='presentation',
        severity='info', message=json.dumps({**record, 'review_source_notes':notes,
                                             'fact_bindings':facts}, ensure_ascii=False)))
    PresentationPlanValidator().validate(candidate.presentation_plan, candidate)
    result.presentation_plan = stamp_editorial_review(candidate.presentation_plan, candidate, origin='repaired')
    result.charts = candidate.charts
    result.validation_warnings = candidate.validation_warnings
    return added
