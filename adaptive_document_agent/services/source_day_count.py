"""Literal day-count parameters in quoted calculation definitions."""
import re

_COUNT = re.compile(r'\b\d+(?:\.\d+)?\s+days?\s+for\s+(?:a|an|the)\s+'
    r'(?:(?:given|calendar|financial|relevant)\s+)?(?:year|(?:[\w]+[- ]months?\s+)?period'
    r'|(?:[a-z]+|\d+)\s+months?\s+ended\s+[a-z]+\s+\d{1,2},\s+\d{4})\b', re.I)
_DEFINITION = re.compile(r'\b(?:calculat\w*|multiply\w*|multipli\w*|convention|defined|definition|uses?)\b', re.I)
_SOURCE_CONTEXT = re.compile(r'\b(?:multiply\w*|multipli\w*|convention|formula|definition|day[- ]count)\b'
                             r'|\bnumber of days\b', re.I)
_PAIRED_BASIS = re.compile(
    r'\b(?:conventions for annual and (?P<months>[a-z]+)-month periods'
    r'|annual and (?P<other>[a-z]+)-month conventions)\b', re.I)
_DURATION_FORMULA = re.compile(
    r'arithmetic mean of (?:the )?opening and ending (?P<numerator>[\w -]+?) divided by '
    r'(?P<denominator>[\w -]+?) for the corresponding period, then '
    r'(?P<adjustment>adjusted for (?:that|the) period[’\']s duration)\b', re.I)
_EXPLICIT_BASIS = re.compile(
    r'\b(?:the\s+)?number of days for (?P<window>the (?:years? ended [a-z]+ \d{1,2}'
    r'|(?:[a-z]+|\d+) months? ended [a-z]+ \d{1,2}, \d{4})) '
    r'(?:is|was|are|were) (?P<days>\d+ days?)\b(?=\s*(?:[.,;]|$))', re.I)
_BASIS_CLAUSE = re.compile(r'\b(?:specifies|defines|uses?|applies|multiplied by|calculated using)\s+'
                           r'(?:a day[- ]count of\s+)?$', re.I)


def expand_day_count_basis(description, quotes):
    """Restore an explicitly named pair of conventions from one literal definition."""
    match = _PAIRED_BASIS.search(description)
    formula = _DURATION_FORMULA.search(description) if not match else None
    if not formula and (not match or not _SOURCE_CONTEXT.search(description[:match.start()])):
        return description
    month = (match['months'] or match['other']) if match else None
    alternatives = set()
    sources = [' '.join(q.text.split()) for q in quotes]
    if formula:
        definition = re.compile(r'arithmetic mean of [^.!?]*?\b' + re.escape(formula['numerator'])
            + r'\b[^.!?]*?\bby ' + re.escape(formula['denominator'])
            + r' for the corresponding period\b[^.!?]*?\bmultiplying by the number of days'
              r'(?: in (?:that|the) period)?\s*\([^()]*\)', re.I)
        sources = [m[0] for text in sources for m in definition.finditer(text)]
    for text in sources:
        terms = literal_day_count_conventions(text)
        if len(terms) != 2:
            continue
        for annual in terms:
            if not annual.casefold().endswith(' year'):
                continue
            for interim in terms - {annual}:
                pair = annual + ' and ' + interim
                if pair in text and (interim.casefold().endswith(f' {month.lower()}-month period')
                                     if month else re.search(r' [\w]+-month period$', interim, re.I)):
                    alternatives.add(pair)
    if len(alternatives) != 1:
        return description
    pair = alternatives.pop()
    if formula:
        rendered = (description[:formula.start('adjustment')] + 'multiplied by the period’s day count ('
                    + pair + ')' + description[formula.end('adjustment'):])
    else:
        rendered = description[:match.start()] + 'conventions that use ' + pair + description[match.end():]
    return rendered if len(rendered) <= 700 else description


def literal_day_count_conventions(text):
    """Read explicit parameters, never derive a duration or a measurement."""
    text = ' '.join(text.split())
    phrases = {match[0] for match in _COUNT.finditer(text)
               if _SOURCE_CONTEXT.search(text[max(0, match.start() - 180):match.start()])}
    # Keep each parameter tied to its own printed period. Never infer either
    # endpoint or derive a day count by calendar arithmetic.
    for match in _EXPLICIT_BASIS.finditer(text):
        before = text[max(0, match.start()-550):match.start()].split('[Separate literal source passage]')[-1]
        if _SOURCE_CONTEXT.search(before) and _DEFINITION.search(before):
            phrases.add(f"{match['days']} for {match['window']}")
    return phrases


def mask_day_count_conventions(text, phrases):
    """Mask only the same literal parameter in a calculation-definition clause."""
    # Match coordinated definitions before masking their first clause. A
    # measured 'turnover was ... days' cannot borrow this parameter.
    ended = [p for p in phrases if ' ended ' in p.casefold() and not _COUNT.fullmatch(p)]
    if ended:
        pattern = re.compile(r'(?<!\w)(?:' + '|'.join(
            r'\s+'.join(map(re.escape, p.split())) for p in sorted(phrases, key=len, reverse=True)) + r')(?!\w)', re.I)
        spans = []
        for m in pattern.finditer(text):
            if (_BASIS_CLAUSE.search(text[:m.start()]) or
                    (spans and text[spans[-1][1]:m.start()].strip().casefold() in ('and', ', and'))):
                spans.append(m.span())
        for start, end in reversed(spans):
            text = text[:start] + ' ' * (end-start) + text[end:]
        phrases = set(phrases) - set(ended)
    for phrase in sorted(set(phrases), key=len, reverse=True):
        pattern = re.compile(r'(?<!\w)' + r'\s+'.join(re.escape(part) for part in phrase.split()) + r'(?!\w)', re.I)
        spans = [m.span() for m in pattern.finditer(text)
                 if _DEFINITION.search(text[max(0, m.start() - 180):m.start()])]
        for start, end in reversed(spans):
            text = text[:start] + ' ' * (end - start) + text[end:]
    return text
