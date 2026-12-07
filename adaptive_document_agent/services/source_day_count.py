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


def expand_day_count_basis(description, quotes):
    """Restore an explicitly named pair of conventions from one literal definition."""
    match = _PAIRED_BASIS.search(description)
    if not match or not _SOURCE_CONTEXT.search(description[:match.start()]):
        return description
    month = match['months'] or match['other']
    alternatives = set()
    for quote in quotes:
        text = ' '.join(quote.text.split())
        terms = literal_day_count_conventions(text)
        if len(terms) != 2:
            continue
        for annual in terms:
            if not annual.casefold().endswith(' year'):
                continue
            for interim in terms - {annual}:
                pair = annual + ' and ' + interim
                if pair in text and interim.casefold().endswith(f' {month.casefold()}-month period'):
                    alternatives.add(pair)
    if len(alternatives) != 1:
        return description
    rendered = description[:match.start()] + 'conventions that use ' + alternatives.pop() + description[match.end():]
    return rendered if len(rendered) <= 700 else description


def literal_day_count_conventions(text):
    """Read explicit parameters, never derive a duration or a measurement."""
    text = ' '.join(text.split())
    return {match[0] for match in _COUNT.finditer(text)
            if _SOURCE_CONTEXT.search(text[max(0, match.start() - 180):match.start()])}


def mask_day_count_conventions(text, phrases):
    """Mask only the same literal parameter in a calculation-definition clause."""
    for phrase in sorted(set(phrases), key=len, reverse=True):
        pattern = re.compile(r'(?<!\w)' + r'\s+'.join(re.escape(part) for part in phrase.split()) + r'(?!\w)', re.I)
        spans = [m.span() for m in pattern.finditer(text)
                 if _DEFINITION.search(text[max(0, m.start() - 180):m.start()])]
        for start, end in reversed(spans):
            text = text[:start] + ' ' * (end - start) + text[end:]
    return text
