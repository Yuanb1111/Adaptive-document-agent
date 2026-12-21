"""Bind quoted figures to source text or a unique cell with explicit units."""
import calendar
import re
from datetime import date

from .decision_periods import flow_matches
from .decision_units import FIGURE, factor, figure_kind, unit_matches


_BREAK = re.compile(r';|[。；]|(?<=[.!?])\s+|\b(?:versus|vs\.?|compared (?:to|with))\s+', re.I)


def figure_tokens(text):
    """Keep digit grouping, currency, percent and scale intact when fitting copy."""
    return [(m[0], factor(text[m.end():]) if m['currency'] else None) for m in FIGURE.finditer(text)]


def _label(text):
    # Only grammatical variants of an existing row label, never inferred synonyms.
    return re.sub(r'\b(\w+)ies\b', r'\1y', ' '.join(text.casefold().split()))


def _period_matches(period, clause, text):
    """A partial date can only use an unambiguous year supplied by this point."""
    if not re.fullmatch(r'\d{4}-\d\d-\d\d', period):
        return bool(re.search(r'(?<!\w)' + re.escape(period) + r'(?!\w)', clause, re.I))
    try:
        d = date.fromisoformat(period)
    except ValueError:
        return False
    months = '|'.join((calendar.month_name[d.month], calendar.month_abbr[d.month]))
    years = set(re.findall(r'\b(?:19|20)\d\d\b', clause)) or set(re.findall(r'\b(?:19|20)\d\d\b', text))
    if years != {str(d.year)}:
        return False
    return bool(re.search(rf'\b{period}\b|\b(?:{months})\.?\s+0?{d.day}\b|'
                          rf'\b0?{d.day}\s+(?:{months})\b|{d.year}年0?{d.month}月0?{d.day}日', clause, re.I))


def _typed_cells(match, clause, text, allowed, candidates, prior_label, amounts, sources):
    kind = figure_kind(match)
    for o, table, totals in candidates:
        row = table.rows[o.row_id]
        related = [item for item in totals if item['page'] in allowed]
        if not unit_matches(o, table, match, clause):
            continue
        if o.as_of_date or re.fullmatch(r'\d{4}-\d\d-\d\d', o.period):
            if not _period_matches(o.period, clause, text) or (o.as_of_date and str(o.as_of_date) != o.period):
                continue
        elif not flow_matches(o.period, clause, amounts, amounts.index(match),
                              sources[row.page if row.page in allowed else related[0]['page']]):
            continue
        label = row.cells[0]
        if prior_label is not None:
            if (o.table_id, label) != prior_label:
                continue
        else:
            # Take the nearest named row before this amount, including "Total X" shown as "X".
            name = _label(label).removeprefix('total ')
            if kind == 'days':
                name = re.sub(r'(?:\s+days?|\s*\(days?\)|天数|天數)$', '', name)
            preceding = _label(clause[:match.start()])
            if not name or not re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', preceding):
                continue
            if any(figure_kind(m) == kind for m in FIGURE.finditer(preceding.rsplit(name, 1)[-1])):
                continue
        yield dict(page=row.page, table=o.table_id, observation=o.id, metric=label,
                   **({'breakdowns':related} if related else {}),
                   row=o.row_id, column=o.column_id, period=o.period, currency=o.currency,
                   header=table.headers[o.column_id], kind=kind, raw=o.raw_value,
                   unit=o.raw_unit or o.display_unit, scale=o.unit_scale, value=o.value)


def _percent_cells(raw, text, page):
    """Check a detached (%) header against the PDF text coordinates, never a bare page hit."""
    blocks = getattr(page, 'text_blocks', ())
    lines = [(line['text'].strip(), line['bbox']) for block in blocks for line in block.get('lines', ())
             if line.get('text') and len(line.get('bbox') or []) == 4]
    for header, box in lines:
        if header not in ('(%)', '%', '（%）'):
            continue
        x = (box[0]+box[2])/2
        height = box[3]-box[1]
        titles = [(b[1], s) for s,b in lines if 0 < box[1]-b[1] < 4*height and b[0] <= x <= b[2]]
        title = ' '.join(s for _,s in sorted(titles))
        years = {y for s,b in lines if -1 <= box[1]-b[1] < 4*height
                 for y in re.findall(r'\b(?:19|20)\d\d\b', s)}
        if (not titles or max(titles)[1].casefold() not in text.casefold()
                or len(years) != 1 or next(iter(years)) not in text):
            continue
        for block in blocks:
            entries = block.get('lines', ())
            for line in entries:
                if line.get('text','').strip() != raw:
                    continue
                cell = line.get('bbox')
                if not cell or len(cell) != 4 or not 0 < cell[1]-box[3] <= 45*height:
                    continue
                if abs((cell[0]+cell[2])/2-x) > 2*height:
                    continue
                row = ' '.join(l['text'].strip() for l in entries if l.get('text') and re.search(r'[^\d.,\s]',l['text']))
                if not row:
                    continue
                yield dict(page=page.page_number, metric=title, row_label=row, period=next(iter(years)),
                           raw=raw, unit='%', header_bbox=list(box), cell_bbox=list(cell))


def quantity_sources(text, allowed, sources, *, observations=None, originals=None, proofs=None):
    """Return just the cited pages supporting numeric copy, retaining table witnesses."""
    linked = set()
    observations = observations or {}
    originals = originals or {}
    previous = {}
    boundary = 0
    for stop in [*_BREAK.finditer(text), None]:
        clause = text[boundary:stop.start() if stop else None]
        comparison = bool(re.search(r'\b(?:versus|vs\.?|compared (?:to|with))\s+$', text[:boundary], re.I))
        if stop:
            boundary = stop.end()
        labels = {}
        figures = list(FIGURE.finditer(clause))
        groups = {}
        for match in figures:
            kind = figure_kind(match)
            if kind:
                groups.setdefault(kind, []).append(match)
        period_labels, verified_periods = set(), set()
        for match in figures:
            token = match[0]
            kind = figure_kind(match)
            pattern = re.compile(r'(?<![\d.,])' + re.escape(token) + r'(?!\d|\.\d|,\d)')
            scale = factor(clause[match.end():]) if kind == 'currency' else None
            found = {p for p in allowed for m in pattern.finditer(sources[p])
                     if scale is None or scale == factor(sources[p][m.end():])}
            if match['period']:
                if found:
                    linked.update(found)
                else:
                    period_labels.add(re.sub(r'\s+', '', token))
                continue
            cells = []
            if kind:
                candidates = [(o, t, totals) for o, t, totals in observations.get(match['raw'], ())
                              if t.rows[o.row_id].page in allowed or any(x['page'] in allowed for x in totals)]
                amounts = groups[kind]
                position = amounts.index(match)
                prior = None
                if (comparison and len(amounts) == len(previous.get(kind, ()))
                        and clause.lstrip().startswith(amounts[0][0])):
                    prior = previous[kind][position]
                elif position and len(labels.get(kind, ())) == position:
                    gap = clause[amounts[position-1].end():match.start()]
                    if (re.search(r'\b(?:and|or|to)\s*$', gap, re.I)
                            or re.fullmatch(r'\s*[,、，]\s*', gap)):
                        prior = labels[kind][-1]
                cells = list(_typed_cells(match, clause, text, allowed, candidates, prior, amounts, sources))
                # A literal in the same table cannot override a conflicting column or period.
                for o, table, _ in candidates:
                    row = table.rows[o.row_id]
                    if o.unit == kind and _label(row.cells[0]) in _label(clause):
                        found.discard(row.page)
            if not cells and found:
                linked.update(found)
                continue
            if clause[:match.start()].rstrip().endswith(('-', '−', '(')):
                raise ValueError(f'Decision quantity {token!r} has no verified signed cell.')
            if not cells and kind == 'percent' and not candidates:
                cells = [item for p in set(allowed) if p in originals
                         for item in _percent_cells(match['raw'], text, originals[p])]
            if len(cells) != 1:
                raise ValueError(f'Decision quantity {token!r} is absent or ambiguous on its cited original pages {allowed}.')
            cell, = cells
            if 'table' in cell:
                labels.setdefault(kind, []).append((cell['table'], cell['metric']))
                verified_periods.add(cell['period'])
            if proofs is not None:
                proofs.append(cell)
            if cell['page'] in allowed:
                linked.add(cell['page'])
            linked.update(item['page'] for item in cell.get('breakdowns', ()))
        if period_labels - verified_periods:
            raise ValueError(f'Unbound financial period in narrative: {sorted(period_labels - verified_periods)}')
        previous = labels
    return linked
