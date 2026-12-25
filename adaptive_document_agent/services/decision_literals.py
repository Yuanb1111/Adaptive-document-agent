"""Resolve typed literals on explicitly cited pages before strict template expansion."""
import calendar
from datetime import date
import re

from .decision_units import FIGURE, figure_kind, _SCALE
from .decision_periods import _DAY, _YEAR


TOKEN = re.compile(r'\[\[([a-zA-Z0-9_-]+)\]\]')
_MONTHS = {name.casefold():i for names in (calendar.month_name,calendar.month_abbr)
           for i,name in enumerate(names) if i}
_MONTH = '(?:' + '|'.join(_MONTHS) + r')\.?'
_DATE = re.compile(
    rf'(?<![\w$])(?:(?P<day>\d{{1,2}})\s+)?(?P<month>{_MONTH})\s+'
    rf'(?:(?P<usday>\d{{1,2}}),?\s+)?(?P<year>{_YEAR})(?![\w-])'
    rf'|(?<![\d-])(?P<iso>{_YEAR}-\d\d-\d\d)(?![\d-])'
    rf'|(?<!\d)(?P<cy>{_YEAR})年(?P<cm>\d{{1,2}})月(?:(?P<cd>\d{{1,2}})日)?', re.I)
_ANNUAL = re.compile(rf'\b(?:fiscal\s+)?years?\s+ended\s+{_DAY},?\s+'
                     rf'(?P<years>{_YEAR}(?:\s+{_YEAR})*)(?!\w|[.,]\d)', re.I)
_YEAR_ONLY = re.compile(rf'{_YEAR}')
_YEAR_CONTEXT = re.compile(r'\b(?:in|during|for|since|year|by|from|through|to)\s+$',re.I)
_BOUNDARY = re.compile(r'[;；。]|(?<=[.!?])\s+')


def _spans(page, text):
    """Exact original quantities in prose, with signs, currency and printed scales."""
    for match in FIGURE.finditer(text):
        a,b = match.span()
        if a and text[a-1] in '-−+(':
            if text[a-1]=='(' and b<len(text) and text[b]==')':
                a,b = a-1,b+1
            elif text[a-1]!='(' and (a<2 or not text[a-2].isdigit()):
                a -= 1
        scale = _SCALE.match(text[b:])
        if scale:
            b += scale.end()
        yield f'p{page}q{a}', dict(page=page, start=a, end=b, raw=text[a:b], display=text[a:b])


_BARE_VALUE = re.compile(r'[+\-−(]?\d+(?:,\d{3})*(?:\.\d+)?\)?')
_ROW_GAP = re.compile(r'(?:\s|[–—-]|n/a|nil)+', re.I)


def prose_spans(page, text):
    """Keep raw text and offsets intact, but issue no prose IDs for unbound table runs or note marks."""
    spans = list(_spans(page, text))
    excluded, run = set(), []
    for i, (_, cell) in enumerate(spans):
        start, literal = cell['start'], cell['raw']
        if re.fullmatch(r'\([0-9]{1,3}\)', literal):
            adjacent = start and (text[start-1].isalnum() or text[start-1] in ')]')
            boundary = text[:start].rstrip()[-1:]
            if adjacent or not boundary or boundary in '.:。；：;':
                excluded.add(i)
        if run and not _ROW_GAP.fullmatch(text[spans[run[-1]][1]['end']:start]):
            run = []
        if not _BARE_VALUE.fullmatch(literal):
            run = []
            continue
        run.append(i)
        # In flattened tables a naked sequence loses both its heading and its
        # column identity. Only a separately verified cell can supply either.
        if len(run) == 3:
            excluded.update(run)
        elif len(run) > 3:
            excluded.add(i)
    yield from (pair for i, pair in enumerate(spans) if i not in excluded)


def _date_parts(match):
    if match['iso']:
        value = date.fromisoformat(match['iso'])
        return value.year,value.month,value.day
    if match['day'] and match['usday']:
        raise ValueError('Ambiguous day.')
    month = int(match['cm']) if match['cy'] else _MONTHS[match['month'].lower().rstrip('.')]
    year = int(match['cy'] or match['year'])
    day = match['day'] or match['usday'] or match['cd']
    date(year,month,int(day or 1))
    return year,month,int(day) if day else None


def calendar_spans(page,text):
    """Keep the literal date or the full annual heading which establishes the FY label."""
    for match in _DATE.finditer(text):
        try:
            parts = _date_parts(match)
        except ValueError:
            continue
        yield f'p{page}d{match.start()}', dict(page=page,start=match.start(),end=match.end(),
            raw=match[0],display=match[0],calendar=list(parts))
    for header in _ANNUAL.finditer(text):
        for year in _YEAR_ONLY.finditer(header['years']):
            start = header.start('years') + year.start()
            yield f'p{page}y{start}', dict(page=page,start=start,end=start+4,raw=year[0],
                display='FY'+year[0],annual_heading=header[0])


def _unique(candidates, anchors, literal, pages):
    if len(candidates)>1 and len(anchors)==1:
        # Never pick the first hit or use general page order as a tie breaker.
        candidates = [key for key,page in candidates if page in anchors]
    else:
        candidates = [key for key,_ in candidates]
    if len(candidates)!=1:
        reason = 'ambiguous' if candidates else 'unverified'
        raise ValueError(f'{reason} numerical literal {literal!r} on cited pages {pages}.')
    return candidates[0]


def _safe_edges(text,start,end):
    # Reject a partial currency, sign, magnitude, or grouped number.
    return not (re.search(r'[\d$€£¥%％]',text[max(0,start-1):start]) or
                re.search(r'[-+−(]\s*$',text[:start]) or
                re.match(r'[.,]\d|\d|[%％]|\s*(?:万|亿|千|倍|bn\b|mn\b|[kmb]\b)',text[end:],re.I))


def _adjacent(cell,anchors,source):
    """An unrelated amount elsewhere on an anchored page cannot break a tie."""
    for anchor in anchors:
        if anchor['page']!=cell['page']:
            continue
        left,right = sorted((cell,anchor),key=lambda c:c['start'])
        if left['end']<=right['start']:
            gap = source[left['end']:right['start']]
            if len(gap)<=90 and not (_BOUNDARY.search(gap) or re.search(r'\d',gap)):
                return True
    return False


def bind_literals(text,pages,book,sources):
    """Produce ordinary reference tokens. Unresolved digits still fail strict expansion."""
    masked = TOKEN.sub(lambda match:' '*len(match[0]), text)
    if not re.search(r'\d',masked):
        return text
    if '[[' in masked or ']]' in masked:
        raise ValueError('Malformed evidence reference.')
    available = [(key,c) for key,c in book.items() if c['page'] in pages and 'start' in c]
    edits = []
    start = 0
    for stop in [*_BOUNDARY.finditer(masked),None]:
        end = stop.start() if stop else len(text)
        clause = masked[start:end]
        linked = [book[key] for key in TOKEN.findall(text[start:end])
                  if key in book and book[key]['page'] in pages and 'start' in book[key]]
        anchors = {c['page'] for c in linked}
        for match in _DATE.finditer(clause):
            year,month,day = _date_parts(match)
            hits = [(key,c['page']) for key,c in available if 'calendar' in c
                    and c['calendar'][:2]==[year,month] and (not day or c['calendar'][2]==day)]
            if day is None and len({book[key]['calendar'][2] for key,_ in hits})>1:
                raise ValueError('Ambiguous month with multiple source dates.')
            if len(hits)>1 and day is not None:
                # Bind an exact calendar label to the dated cells in this
                # point. Do not resolve repeated amounts or partial dates.
                iso = date(year,month,day).isoformat()
                cited = [book[k] for k in TOKEN.findall(text)
                         if k in book and book[k].get('observation')
                         and book[k].get('period')==iso and book[k]['page'] in pages]
                for cell in cited:
                    exact = [(k,p) for k,p in hits if p==cell['page'] and book[k]['raw']==match[0]]
                    if exact:
                        # All matches are the same calendar label on the
                        # verified cell's page. The cell binds the amount.
                        hits = exact[:1]
                        break
            key = _unique(hits,anchors,match[0],pages)
            edits.append((start+match.start(),start+match.end(),key))
        remainder = _DATE.sub(lambda m:' '*len(m[0]),clause)
        for _,span in _spans(0,remainder):
            a,b = span['start'],span['end']
            raw = span['raw']
            number = FIGURE.match(raw.lstrip('-+−('))
            if not number or not _safe_edges(remainder,a,b):
                continue
            fiscal = number['period']
            if _YEAR_ONLY.fullmatch(raw):
                if not (_YEAR_CONTEXT.search(remainder[:a])
                        or remainder[b:].startswith('年')):
                    continue
            elif not fiscal and figure_kind(number) not in ('currency','percent','days','multiple'):
                continue
            value = re.sub(r'\s+','',raw) if fiscal else raw
            hits = []
            for key,c in available:
                if c['display']!=value:
                    continue
                src = sources[c['page']]
                if not _safe_edges(src,c['start'],c['end']):
                    continue
                if _YEAR_ONLY.fullmatch(raw) and not (
                        _YEAR_CONTEXT.search(src[:c['start']])
                        or src[c['end']:].startswith('年')):
                    continue
                hits.append((key,c['page']))
            if len(hits)>1 and len(anchors)==1 and not fiscal:
                nearby = {page for key,page in hits if _adjacent(book[key],linked,sources[page])}
                key = _unique(hits,anchors & nearby,raw,pages)
            else:
                key = _unique(hits,anchors,raw,pages)
            edits.append((start+a,start+b,key))
        if stop:
            start = stop.end()
    for a,b,key in sorted(edits,reverse=True):
        text = text[:a]+'[['+key+']]'+text[b:]
    return text
