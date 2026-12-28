"""Literal complete grids from independent ruling and decoded word geometry.

This inventory is independent of analytical row selection. It retains headings,
blank subtotals, wrapped labels, notes and rotated page provenance.
"""
import re
from statistics import median

from adaptive_document_agent.models.table import ExtractedTable
from adaptive_document_agent.utils.ids import stable_id
from .source_geometry import page_geometry, rotate_box

_VALUE=re.compile(r'^(?:(?=[-+\d,.()%/]*\d)[-+\d,.()%/]+|N/A|Nil|[—–-])$')


def value_words(line,left):
    for index,word in enumerate(line.words):
        prior=line.words[index-1] if index else None
        if (index == 0 and word.text in {"–", "—", "-"} and len(line.words) > 1
                and any(c.isalpha() for c in line.words[1].text)):
            # The indent marker before a row name is not a missing value.
            continue
        if (_VALUE.fullmatch(word.text) and word.left>left+20
                and (prior is None or word.left-prior.right>8)):
            return [w for w in line.words[index:] if _VALUE.fullmatch(w.text)]
    return []


def _prose(line,left):
    if value_words(line,left):
        return False
    gaps=[b.left-a.right for a,b in zip(line.words,line.words[1:])]
    return len(line.text)>85 and max(gaps,default=0)<12


def table_regions(lines,rules,height):
    """Join adjacent ruled bands only while no intervening body prose exists."""
    bands=[]
    for index,(left,top,right) in enumerate(rules):
        bottom=rules[index+1][1] if index+1<len(rules) else height-42
        content=[l for l in lines if top-.5<=l.top and l.bottom<=bottom+.5
                 and l.words and l.words[0].left>=left-2 and l.words[-1].right<=right+3]
        if not content or any(_prose(l,left) for l in content):
            continue
        if any(re.match(r'(?i)^notes?\s*[:：]',l.text) for l in content):
            continue  # Annotations after a closing rule are outside the grid.
        numeric=[l for l in content if value_words(l,left)]
        has_data=any(any(w.left<min(v.left for v in value_words(l,left))-8 for w in l.words)
                     for l in numeric)
        has_data=has_data or any(len(value_words(l,left))>=2 and not _year_header(value_words(l,left))
                                for l in numeric)
        if (not has_data and any(l.words[0].left<left+18 and len(l.text)>6 for l in content)):
            continue  # A separate left-aligned caption between closed tables.
        bands.append((left,top,right,bottom,content,has_data))
    groups=[]
    for band in bands:
        if (groups and abs(groups[-1][-1][3]-band[1])<1
                and min(groups[-1][-1][2],band[2])-max(groups[-1][-1][0],band[0])>40):
            groups[-1].append(band)
        else:
            groups.append([band])
    return [(min(b[0] for b in g),g[0][1],max(b[2] for b in g),g[-1][3],
             [l for b in g for l in b[4]]) for g in groups if any(b[5] for b in g)]


def _anchors(lines,left):
    records=[(line,value_words(line,left)) for line in lines]
    # Header years without a left-hand label do not establish a body row.
    labelled=[(line,values) for line,values in records if values and _row_label(line,values,left)]
    if not labelled:
        labelled=[(line,values) for line,values in records if len(values)>=2 and not _year_header(values)]
        if not labelled:
            return []
    count=max(len(values) for _,values in labelled)
    full=[values for _,values in labelled if len(values)==count]
    result=[]
    for column in range(count):
        values=[row[column] for row in full]
        starts,ends=[v.left for v in values],[v.right for v in values]
        align='right' if max(ends)-min(ends)<=max(starts)-min(starts) else 'left'
        result.append((median(starts),median(ends),align))
    return result


def _column(word,anchors):
    data_left=min(a for a,b,_ in anchors)
    if word.right<data_left-5:
        return 0
    return 1+min(range(len(anchors)),key=lambda i:abs(
        (word.right if anchors[i][2]=='right' else word.left)-
        (anchors[i][1] if anchors[i][2]=='right' else anchors[i][0])))


def _within_columns(line, columns):
    """Use only complete words inside one strip. Never split a crossing word."""
    indices = []
    for word in line.words:
        hits = [i for i, (start, end) in enumerate(columns)
                if start - 1 <= word.left and word.right <= end + 1]
        if len(hits) != 1:
            return None
        indices.append(hits[0])
    return indices


def _column_bands(lines, guides):
    """Require one row of aligned, individually underlined headings."""
    bands = []
    for a, y, b in sorted(guides, key=lambda line: line[1]):
        if not bands or y - bands[-1][0] > 1:
            bands.append((y, set()))
        bands[-1][1].add((a, b))
    for y, segments in bands:
        columns = tuple(sorted(segments))
        if len(columns) < 2 or any(a - b <= 2 for (_, b), (a, _) in zip(columns, columns[1:])):
            continue
        if any(-1 <= y - line.bottom <= max(4, line.size)
               and set(_within_columns(line, columns) or ()) == set(range(len(columns)))
               for line in lines):
            yield y, columns


def _band_boundaries(lines, rules, guides, height):
    """A wide column underline is not a separate table border.

    Inside a page frame, prose can also precede a new grid. Start a
    separate band only at a complete reporting-date heading followed
    directly by the ruled fields and a corroborating numeric body.
    """
    from .record_table_headers import reporting_period_row
    boundaries = set(rules)
    for y, columns in _column_bands(lines, guides):
        if len(columns) < 3:
            continue
        left, right = columns[0][0], columns[-1][1]
        prior = [r for r in rules if r[1] < y - 1]
        if not prior or abs(prior[-1][0] - left) > 2 or abs(prior[-1][2] - right) > 2:
            continue
        top = prior[-1][1]
        bottom = next((v for _, v, _ in rules if v > y + 1), height - 42)
        block = [l for l in lines if top < l.top and l.bottom <= bottom + .5]
        body = [l for l in block if l.top > y]
        anchors = _anchors(body, left)
        if (not body or not anchors
                or _ruled_columns([l for l in block if l.top < y], body[0].top,
                                   anchors, guides, left, right) != columns):
            continue
        for a, b in columns:
            boundaries.discard((round(a, 2), round(y, 2), round(b, 2)))
        dates = [l for l in block if l.bottom < y and reporting_period_row([l.text])]
        if not dates or not any(_prose(l, left) and l.bottom < dates[-1].top for l in block):
            continue
        date = dates[-1]
        tiers = [l for l in block if date.bottom < l.top < y]
        if tiers and all(_within_columns(l, columns) and not value_words(l, left) for l in tiers):
            boundaries.add((left, date.top, right))
    return sorted(boundaries, key=lambda r: r[1])


def _ruled_columns(header, body_top, anchors, guides, left, right):
    """Prove a full set of column underlines in reading coordinates.

    Numbers embedded in a wide text cell can act like a third numeric
    anchor. The nearest anchor then misplaces shorter words. Require a
    distinct printed heading in every strip, including the row-label strip,
    and agreement with all body anchors before using physical boundaries.
    """
    if not header or not guides:
        return ()
    candidates = set()
    for y, columns in _column_bands(header, guides):
        if (not header[0].top < y < body_top or len(columns) != len(anchors) + 1
                or abs(columns[0][0] - left) > 2 or abs(columns[-1][1] - right) > 2):
            continue
        if not all(a <= (x + z) / 2 <= b
                   for (a, b), (x, z, _) in zip(columns[1:], anchors, strict=True)):
            continue
        candidates.add(columns)
    return next(iter(candidates)) if len(candidates) == 1 else ()


def _row_label(line,values,left):
    return (any(w.right<values[0].left-8 for w in line.words)
            and line.words[0].left<left+max(20,(values[0].left-left)*.5))


def _year_header(values):
    return all(re.fullmatch(r'(?:19|20)\d{2}',v.text) for v in values)


def _header(line,anchors,guides,left,right,period_bands=()):
    groups=[]
    for word in line.words:
        if not groups or word.left-groups[-1][-1].right>7:
            groups.append([])
        groups[-1].append(word)
    centers=[(a+b)/2 for a,b,_ in anchors]
    label_boundary=(anchors[0][0]-(anchors[1][0]-anchors[0][0])*.55 if len(anchors)>1
                    else (left+anchors[0][0])/2)
    row=['']*(len(anchors)+1)
    spans=[]
    for group in groups:
        start,end=group[0].left,group[-1].right
        text=' '.join(w.text for w in group)
        center=(start+end)/2
        candidates=[(y-line.bottom,a,b) for a,y,b in guides if
                    -1<=y-line.bottom<38 and a-2<=center<=b+2 and b-a<(right-left)*.9]
        covered=[]
        if candidates:
            _,a,b=min(candidates)
            covered=[c+1 for c,x in enumerate(centers) if a-2<=x<=b+2]
        if len(covered)>1:
            column=covered[0]
            spans.append((column,covered[-1]))
            row[column]+=(' ' if row[column] else '')+text
        else:
            # A short flush-right phrase (e.g. "% of ...") fits wholly
            # between two proved right edges. Its leading symbol must not
            # drift left just because that column's numbers are narrow.
            flush = [i for i, (_, edge, align) in enumerate(anchors)
                     if i and align == anchors[i-1][2] == 'right'
                     and anchors[i-1][1] + 2 < start and abs(end-edge) <= 2]
            if len(group) > 1 and len(flush) == 1 and not row[flush[0]+1]:
                row[flush[0]+1] = text
                continue
            # A complete date phrase can be wider than its one value column.
            # Keep its words together only with unique center alignment. Word
            # assignment would otherwise split 'As' into the adjacent year.
            if re.fullmatch(r'(?i)As\s+(?:at|of)\s+(?:\d{1,2}\s+[A-Za-z]+|[A-Za-z]+\s+\d{1,2}),?', text):
                gap=min((b-a for a,b in zip(centers,centers[1:])),default=0)
                aligned=[c+1 for c,x in enumerate(centers) if gap>0 and abs(center-x)<gap*.45]
                if len(aligned)==1:
                    column=aligned[0]
                    row[column]+=(' ' if row[column] else '')+text
                    continue
            # Narrow adjacent headings may be separated by less than a word
            # gap. Use their body-column alignment, not the phrase's center.
            for word in group:
                options = range(len(anchors))
                # A word under a proved date strip cannot drift into the
                # previous period just because its first word is short.
                strips = [(a,b) for a,b in period_bands if a-1 <= word.left and word.right <= b+1]
                if len(strips) == 1:
                    a,b = strips[0]
                    options = [i for i,x in enumerate(centers) if a-2 <= x <= b+2] or options
                column=0 if word.right<label_boundary else 1+min(options,
                    key=lambda c:abs((word.right if anchors[c][2]=='right' else (word.left+word.right)/2)-
                                     (anchors[c][1] if anchors[c][2]=='right' else centers[c])))
                row[column]+=(' ' if row[column] else '')+word.text
    return row,spans


def _body_start(lines, anchors, left):
    from .record_table_headers import reporting_period_row
    body_start=next((i for i,l in enumerate(lines) if value_words(l,left)
                     and _row_label(l,value_words(l,left),left)
                     and not reporting_period_row([l.text])),len(lines))
    if body_start==len(lines):
        body_start=next((i for i,l in enumerate(lines) if len(value_words(l,left))==len(anchors)
                         and not _year_header(value_words(l,left))
                         and not reporting_period_row([l.text])),len(lines))
    # Keep wrapped first labels/section headers as body, never column headings.
    while (body_start and not reporting_period_row([lines[body_start-1].text])
           and max(w.right for w in lines[body_start-1].words)<min(a for a,b,_ in anchors)-5):
        body_start-=1
    return body_start


def _split_calendar_schedules(region):
    """A new owner, dated columns and their own units start a separate grid."""
    from .reporting_scope import literal_reporting_scope
    from .source_period_groups import aligned_day_month_tier
    from .source_header_scope import _UNIT_CELL

    left, top, right, bottom, lines = region
    cuts = [0]
    for i in range(2, len(lines)-4):
        if not literal_reporting_scope(lines[i].text):
            continue
        days, years, units = lines[i+1:i+4]
        labels = [w.text for w in years.words]
        if (not all(re.fullmatch(r'(?:19|20)\d{2}', label) for label in labels)
                or len(labels) != len(units.words) or not all(_UNIT_CELL.fullmatch(w.text) for w in units.words)
                or not aligned_day_month_tier(days, years, ['', *labels])
                or not any(len(value_words(row, left)) == len(labels) for row in lines[i+4:i+9])):
            continue
        start = i
        if re.fullmatch(r"\d+[.)]?\s+[A-Z][^.;:!?]{2,95}", lines[i-1].text):
            start -= 1
        if (not any(len(value_words(line, left)) >= 2 for line in lines[cuts[-1]:start])
                or len(value_words(lines[start-1], left)) < 2):
            continue
        cuts.append(start)
    cuts.append(len(lines))
    return [(left, top if start == 0 else lines[start].top, right,
             bottom if end == len(lines) else lines[end].top, lines[start:end])
            for start, end in zip(cuts, cuts[1:])]


def _split_repeated_headers(region):
    """Separate source grids when a later block repeats its column headings.

    A page border can enclose several independent tables. Joining their rows
    would make the first period and unit declarations govern later blocks.
    Require multiple ordered literal header matches before a new data row;
    ordinary row labels or a lone date cannot establish a new table.
    """
    left,top,right,bottom,lines=region
    anchors=_anchors(lines,left)
    if not anchors:
        return [region]
    first=_body_start(lines,anchors,left)
    signature=lambda line: ' '.join(line.text.casefold().split())
    headers=[signature(line) for line in lines[:first]]
    cuts=[]
    index=first+1
    while index<len(lines):
        line_key=signature(lines[index])
        matches=[i for i,key in enumerate(headers) if key==line_key and re.search(r'[a-zA-Z\u3400-\u9fff]',key)]
        if not matches:
            index+=1
            continue
        following=next((i for i in range(index+1,min(len(lines),index+len(headers)+3))
                        if value_words(lines[i],left) and _row_label(lines[i],value_words(lines[i],left),left)),None)
        if following is None:
            index+=1
            continue
        matched=[]
        cursor=matches[0]
        for line in lines[index:following]:
            key=signature(line)
            position=next((i for i in range(cursor,len(headers)) if headers[i]==key),None)
            if position is not None:
                matched.append(key)
                cursor=position+1
        if len(set(matched))>=2:
            # A reporting-date caption can precede the repeated field names.
            # Keep it with the new block instead of leaving its year among the
            # previous block's numeric cells. Only adjacent complete date
            # declarations qualify, including wrapped source lines.
            from .record_table_headers import reporting_period_row
            start=index
            lower=cuts[-1]+1 if cuts else first+1
            for count in range(1,min(3,index-lower)+1):
                prefix=lines[index-count:index]
                sequence=[*prefix,lines[index]]
                if (all(0<=b.top-a.bottom<=35 for a,b in zip(sequence,sequence[1:]))
                        and reporting_period_row([line.text for line in prefix])):
                    start=index-count
            cuts.append(start)
            index=following+1
        else:
            index+=1
    bounds=[0,*cuts,len(lines)]
    return [(left,top if start==0 else lines[start].top,right,
             bottom if end==len(lines) else lines[end].top,lines[start:end])
            for start,end in zip(bounds,bounds[1:])]


def _shared_hanging_indent(previous, line, following):
    """Two wrapped lines can share an indent despite a bad font-size estimate."""
    if not following:
        return False
    cells, end = following
    return (any(cells[1:]) and bool(cells[0]) and end.top-line.bottom < 10
            and line.words[0].left > previous.words[0].left + 2
            and abs(end.words[0].left-line.words[0].left) < 2
            and abs(end.size-line.size) < 2)


def _wrapped_section_ends(body):
    """Keep an indented continuation through its colon with the preceding heading."""
    joined = []
    for row, line in body:
        label = row[0].strip()
        if (joined and not any(row[1:]) and label.endswith((':', '：'))
                and label[:1].islower()):
            prior, first = joined[-1]
            if (prior[0] and not any(prior[1:]) and not prior[0].endswith((':', '：', '.'))
                    and line.words[0].left > first.words[0].left + 2
                    and abs(line.size - first.size) < 2 and line.top - first.bottom < 10
                    and first.words[-1].right > line.words[-1].right):
                joined[-1] = ([prior[0] + ' ' + label, *prior[1:]], first)
                continue
        joined.append((row, line))
    return joined


def _after_column_rules(previous, line, guides):
    """A new left-aligned heading after a ruled band can precede a wrapped row."""
    if not previous or not any(previous[0][1:]):
        return False
    edge = previous[1].bottom
    return len({round(x) for x,y,right in guides if edge <= y <= line.top
                and x > line.words[-1].right and right - x > 12}) >= 2


def _ruled_boundaries(rows, lines, guides, left):
    """Locate a whole row between two sets of individual column rules."""
    starts = [(line.text, i) for i,line in enumerate(lines)]
    bands = []
    for index, cells in enumerate(rows):
        if not cells[0] or sum(bool(v) for v in cells[1:]) < 2:
            continue
        full = ' '.join(v for v in cells if v)
        matches = [i for text,i in starts if full == text or full.startswith(text + ' ')]
        if len(matches) != 1:
            continue
        start, = matches
        if not start or abs(lines[start].words[0].left - left) > 3:
            continue
        for end in range(start, min(start + 4, len(lines)-1)):
            if ' '.join(line.text for line in lines[start:end+1]) != full:
                continue
            values = value_words(lines[end], left)
            if len(values) < 2:
                break

            def divided(lo, hi):
                # A full-width border alone is not a per-column separator.
                # Accounting parentheses can extend beyond the right rule.
                centers = [(w.left + w.right) / 2 for w in values]
                hits = [(y, [c for c in centers if x <= c <= right])
                        for x,y,right in guides if lo <= y <= hi]
                return any({cs[0] for y,cs in hits if len(cs) == 1 and abs(y-base) < 1} == set(centers)
                           for base,_ in hits)

            if (divided(lines[start-1].bottom,lines[start].top)
                    and divided(lines[end].bottom,lines[end+1].top)):
                bands.append(index)
            break
    return bands


def _grid(lines,left,right,guides):
    anchors=_anchors(lines,left)
    if not anchors:
        return [],[],[]
    width=len(anchors)+1
    body_start=_body_start(lines,anchors,left)
    columns = (_ruled_columns(lines[:body_start], lines[body_start].top, anchors, guides, left, right)
               if body_start < len(lines) else ())
    headers,body,spans=[],[],[]
    period_bands = ()
    for index,line in enumerate(lines):
        if index<body_start:
            row,merges=_header(line,anchors,guides,left,right,period_bands)
            if headers and not merges and not any(r == index-1 for r, _, _ in spans):
                from .source_period_groups import aligned_day_month_tier
                aligned = aligned_day_month_tier(lines[index-1], line, row)
                if aligned:
                    headers[-1] = aligned
            headers.append(row)
            spans.extend((index,a,b) for a,b in merges)
            if len(merges) >= 2:
                from .source_header_scope import _PERIOD_CELL
                if all(_PERIOD_CELL.fullmatch(row[a]) for a,b in merges):
                    period_bands = tuple({(a,b) for a,y,b in guides if -1 <= y-line.bottom <= line.size+3
                                          and b-a < (right-left)*.9})
            continue
        cells=[[] for _ in range(width)]
        positions = _within_columns(line, columns) if columns else None
        for i, word in enumerate(line.words):
            column = positions[i] if positions is not None else _column(word, anchors)
            cells[column].append(word.text)
        row=[' '.join(c) for c in cells]
        if index == body_start and index + 1 < len(lines):
            from .source_period_groups import corner_year_tier
            # A ruled divider under the year line separates the named
            # top-left header from actual quantities, even with a row label.
            if corner_year_tier(headers, row) and any(
                    a <= left + 2 and b >= right - 2
                    and line.bottom - .5 <= y <= lines[index+1].top + .5 for a, y, b in guides):
                headers.append(row)
                continue
        body.append((row,line))
    body = _wrapped_section_ends(body)
    merged=[]
    for i,(row,line) in enumerate(body):
        values=any(row[1:])
        if merged and not values and row[0] and not row[0].endswith(':'):
            prior,previous=merged[-1]
            # A preceding label-only line and the numeric continuation share
            # a hanging indent. Preserve section titles/colon parents separately.
            # A detached dot leader has its own horizontal origin. Using
            # it as the start of the next label destroys the hanging indent
            # that binds that label to its numeric continuation.
            if (not any(prior[1:]) and prior[0].strip(' .…·') and row[0].strip(' .…·')
                    and not prior[0].endswith((':','：')) and line.top-previous.bottom<10
                    and not (i > 1 and i+1 < len(body)
                        and abs(previous.words[0].left-line.words[0].left) < 2
                        and line.words[-1].right > previous.words[-1].right
                        and any(body[i+1][0][1:])
                        and body[i+1][1].words[0].left > line.words[0].left+2
                        and _after_column_rules(body[i-2], previous, guides))
                    and (abs(previous.size-line.size)<2
                         or _shared_hanging_indent(previous,line,body[i+1] if i+1<len(body) else None))):
                prior[0]+=' '+row[0]
                previous.bottom=line.bottom
                continue
        if merged and values:
            prior,previous=merged[-1]
            if (not any(prior[1:]) and prior[0].strip(' .…·') and not prior[0].endswith(':')
                    and line.top-previous.bottom<10 and row[0]
                    and line.words[0].left>previous.words[0].left+2):
                row[0]=prior[0]+' '+row[0]
                merged.pop()
        # Wrapped text in a value-only qualitative column belongs to its prior
        # row (e.g. the remainder of a useful-life sentence).
        if merged and not row[0] and any(row[1:]) and not value_words(line,left):
            prior,previous=merged[-1]
            if line.top-previous.bottom<10:
                for column,text in enumerate(row):
                    if text:
                        prior[column]+=(' ' if prior[column] else '')+text
                continue
        merged.append((row,line))
    return headers,[row for row,_ in merged],spans


def _notes(lines,tables):
    """Numbered and unnumbered small-print notes, with exact continuation text."""
    for index,table in enumerate(tables):
        bottom=table.reading_bbox[3]
        limit=tables[index+1].reading_bbox[1] if index+1<len(tables) else float('inf')
        eligible=[l for l in lines if bottom<l.top<limit]
        collecting=False
        note_size=0
        paragraph=[]
        for line in eligible:
            marker=re.match(r'(?i)^(?:notes?\s*[:：]|\(\d+\))',line.text)
            if marker:
                if paragraph:
                    table.raw_footnotes.append('\n'.join(paragraph))
                paragraph=[line.text]
                collecting=True
                note_size=line.size
            elif collecting and line.size<=note_size+.7 and not re.fullmatch(r'[–—-]\s*\d+\s*[–—-]',line.text):
                paragraph.append(line.text)
            elif collecting:
                break
        if paragraph:
            table.raw_footnotes.append('\n'.join(paragraph))


def extract_ruled_source_tables(textpage,page,page_number):
    lines,rules,rotation=page_geometry(textpage,page)
    height=page.rect.width if rotation in (90,270) else page.rect.height
    guides=[]
    for drawing in page.get_drawings():
        box=rotate_box(tuple(drawing['rect']),page.rect.width,page.rect.height,rotation)
        if box[2]-box[0]>12 and box[3]-box[1]<2:
            guides.append((box[0],(box[1]+box[3])/2,box[2]))
    rules = _band_boundaries(lines, rules, guides, height)
    regions=[part for region in table_regions(lines,rules,height)
             for block in _split_repeated_headers(region) for part in _split_calendar_schedules(block)]
    tables=[]
    region_count = len(regions)
    reading_width=page.rect.height if rotation in (90,270) else page.rect.width
    from .ruled_chart_grids import chart_grids
    from .ruled_header_bands import recover_band, scoped_caption
    for region in regions:
        panels = chart_grids(region, lines, rules, page_number, reading_width, height, rotation)
        if panels:
            tables.extend(panels)
            region_count += len(panels) - 1
            continue
        recovered, record_grid = recover_band(region, lines, rules, guides)
        left,top,right,bottom,content = recovered
        headers,rows,spans=record_grid or _grid(content,left,right,guides)
        if not rows:
            continue
        reading_bbox=(left,top,right,bottom)
        bbox=rotate_box(reading_bbox,reading_width,height,(-rotation)%360)
        table=ExtractedTable(table_id=stable_id('ruled_source',page_number,reading_bbox),page=page_number,
            raw_cells=rows,raw_header_cells=headers,raw_header_lines=[l.text for l in content[:len(headers)]],
            ruled_row_boundaries=_ruled_boundaries(rows,content,guides,left) if not record_grid else [],
            raw_header_spans=spans,source_record_grid=record_grid is not None,
            raw_body_lines=[l.text for l in content[len(headers):]],bbox=bbox,confidence=.9,
            reading_bbox=reading_bbox,source_rotation=rotation,source_layout_status='checked')
        table.raw_context_lines=[l.text for i,l in enumerate(lines) if 0<top-l.bottom<25
            and l.words[0].left<left+15 and len(l.text)<100 and not _prose(l,left)
            and not (i and 0<l.top-lines[i-1].bottom<8 and abs(l.size-lines[i-1].size)<.7
                     and _prose(lines[i-1],left))]
        caption = scoped_caption(lines, top)
        if caption:
            table.table_title = caption
            table.raw_context_lines = [caption, *(line for line in table.raw_context_lines
                                                  if line not in caption)]
        tables.append(table)
    _notes(lines,tables)
    # A ruled grid is not permission to discard a separate unruled grid on
    # the same page. Leave potentially aligned outside data to the fallback.
    outside=[l for l in lines if len(value_words(l,0))>=2
             and not _year_header(value_words(l,0))
             and not re.match(r'(?i)^(?:notes?\s*[:：]|\(\d+\))',l.text)
             and not any(t.reading_bbox[1]-.5<=l.top<=t.reading_bbox[3]+.5 for t in tables)]
    from .source_table_audit import table_digest
    return tables,{'method':'independent_decoded_ruling_geometry','status':'checked',
                   'rotation':rotation,'table_ids':[t.table_id for t in tables],
                   'table_digests':{t.table_id:table_digest(t) for t in tables},
                   'outside_aligned_rows':len(outside) if len(outside)>=2 else 0,
                   'region_count':region_count,'unresolved_regions':region_count-len(tables)}
