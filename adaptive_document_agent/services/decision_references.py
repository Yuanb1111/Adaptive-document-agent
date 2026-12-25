"""Compile untrusted reference tokens to literal source spans and validated table cells."""
import calendar
from collections import defaultdict
from datetime import date
import re

from .decision_units import FIGURE, unit_matches, _SCALE, cell_digits
from .financial_formatter import currency_from_unit
from .decision_literals import TOKEN, bind_literals, calendar_spans, prose_spans


_SCALE_NAMES = {1:'', 1000:' thousand', 10**6:' million', 10**9:' billion'}


def _cell(o, table):
    """Confirm unit/header agreement independently of the writer's text."""
    row = table.rows[o.row_id]
    digits = cell_digits(o)
    if o.unit == 'currency':
        if o.unit_scale not in _SCALE_NAMES or not (currency := currency_from_unit(o.raw_unit)):
            return None
        suffix = _SCALE_NAMES[o.unit_scale]
        unit = currency
        amount = currency + digits + suffix
    else:
        unit = {'percent':'%', 'days':' days', 'multiple':'x'}[o.unit]
        amount = digits + unit
    # Parentheses/minus belong to the raw number. Validate the unit with a
    # positive placeholder so a loss is never reinterpreted as an unsigned value.
    sample = unit + '1' + suffix if o.unit == 'currency' else '1' + unit
    token = FIGURE.match(sample)
    if not token or not unit_matches(o, table, token, sample):
        return None
    label = row.cells[0]
    text = f'{label} ({o.period}) {amount}'
    return dict(page=row.page, table=o.table_id, observation=o.id, metric=label,
                row=o.row_id, column=o.column_id, period=o.period, currency=o.currency,
                header=table.headers[o.column_id], kind=o.unit, raw=o.raw_value,
                unit=o.raw_unit or o.display_unit, scale=o.unit_scale, value=o.value, display=text)


def reference_book(observations, pages, *, calendar_refs=False):
    book = {}
    for candidates in observations.values():
        for o, table, _ in candidates:
            if not (cell := _cell(o, table)) or cell['page'] not in pages:
                continue
            if o.id in book or not TOKEN.fullmatch('[[' + o.id + ']]'):
                raise ValueError('Invalid or ambiguous decision observation ID.')
            book[o.id] = cell
    for page, text in pages.items():
        if calendar_refs:
            for key, span in calendar_spans(page,text):
                if key in book:
                    raise ValueError('Duplicate date evidence identifier.')
                book[key] = span
        for key, span in prose_spans(page, text):
            if key in book:
                raise ValueError('Duplicate decision source reference.')
            book[key] = span
    return book


def writer_references(result, pages):
    from .decision_evidence import quoted_figures
    book = reference_book(quoted_figures(result, set(pages)), pages)
    cells, spans = [], defaultdict(list)
    for key, source in book.items():
        if 'observation' in source:
            cells.append([key, source['page'], source['display'], source['header']])
        else:
            spans[source['page']].append([key, source['display']])
    return dict(cells=cells, prose_by_page=dict(spans))


def date_references(pages):
    """Expose complete, page-specific dates from the verified writer context."""
    result = {}
    for page, text in pages.items():
        dates = [[key, item['raw']] for key, item in calendar_spans(page, text)
                 if 'calendar' in item]
        if dates:
            result[page] = dates
    return result


def expand(template, allowed, book, *, strict):
    plain = TOKEN.sub(' ', template)
    if '[[' in plain or ']]' in plain or (strict and re.search(r'\d', plain)):
        raise ValueError('Use only supplied evidence references for numerical prose.')
    witnesses = []
    def substitute(match):
        key = match[1]
        cell = book.get(key)
        if not cell or cell['page'] not in allowed:
            raise ValueError(f'Unknown or uncited source reference {key!r}.')
        before, after = template[:match.start()], template[match.end():]
        if (re.search(r'[-+−$(£€%]\s*$', before) or re.match(r'\s*[%％]', after)
                or _SCALE.match(after) or re.search(r'(?:RMB|CNY|USD|HKD|EUR)\s*$', before, re.I)):
            raise ValueError('Do not modify the sign, currency or scale of a reference.')
        witnesses.append(dict(reference=key, **cell))
        return cell['display']
    return TOKEN.sub(substitute, template), plain, witnesses


def _legacy_template(point, aliases, book):
    """Only expand a shortened stock date paired with a unique named exhibit cell."""
    text = point.text
    edits = []
    for match in FIGURE.finditer(text):
        if not match['currency']:
            continue
        prefix = re.split(r'[;。；]|(?<=[.!?])\s+', text[:match.start()])[-1]
        date_context = prefix
        for start, end, _ in reversed(edits):
            origin = match.start() - len(prefix)
            if start >= origin:
                date_context = date_context[:start-origin] + date_context[end-origin:]
        options = set()
        for label, cells in aliases.items():
            name = re.search(r'(?<!\w)' + re.escape(label) + r'\s+(?:(?:was|were|of|at)\s+)?$', prefix, re.I)
            if not name:
                continue
            for o in cells:
                cell = book.get(o.id)
                if (not cell or cell['page'] not in point.context_pages or o.unit!='currency'
                        or not o.as_of_date or str(o.as_of_date)!=o.period or o.raw_value!=match['raw']):
                    continue
                d = date.fromisoformat(o.period)
                months = [m.lower() for m in calendar.month_name[1:] if re.search(rf'\b{m}\b',prefix,re.I)]
                # Never replace a different day, year or period supplied by the author.
                if months != [calendar.month_name[d.month].lower()] or re.search(r'\d', date_context):
                    continue
                scale = _SCALE.match(text[match.end():])
                end = match.end() + (scale.end() if scale else 0)
                amount = text[match.start():end]
                if not cell['display'].endswith(' ' + amount):
                    continue
                start = match.start() - len(prefix) + name.start()
                preceding = re.search(rf'\b{calendar.month_name[d.month]}\s+$', text[:start], re.I)
                options.add((preceding.start() if preceding else start, end, o.id))
        if len(options)>1:
            raise ValueError('Ambiguous shortened exhibit citation.')
        if options:
            edits.append(options.pop())
    for start,end,key in reversed(edits):
        text = text[:start] + '[[' + key + ']]' + text[end:]
    return text


def points(draft):
    for i, page in enumerate(draft.pages, 1):
        for j, point in enumerate(getattr(page, 'points', ()), 1):
            yield f'{i}.{j}', point


def materialize(result, draft, rows, sources, *, legacy=False):
    """Keep templates outside the model schema. Recheck them at every read boundary."""
    from .decision_evidence import quoted_figures
    cited = {n for _, p in points(draft) for n in p.context_pages}
    if not cited <= sources.keys():
        raise ValueError('Missing cited physical page.')
    book = reference_book(quoted_figures(result, cited), {p:sources[p] for p in cited},calendar_refs=True)
    aliases = defaultdict(list)
    for page in draft.exhibits:
        for m in page.measures:
            aliases[m.label].extend(rows[m.series].observations)
    templates = {}
    for key,point in points(draft):
        try:
            template = (_legacy_template(point, aliases, book) if legacy
                        else bind_literals(point.text,point.context_pages,book,sources))
            visible, _, witnesses = expand(template, point.context_pages, book, strict=not legacy)
        except ValueError as exc:
            raise ValueError(f'Point {key}: {exc}') from exc
        if witnesses:
            templates[id(point)] = template
            point.text = visible
    return templates
