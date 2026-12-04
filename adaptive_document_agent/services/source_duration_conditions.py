"""Match worded duration boundaries to exact source comparators, counts and units."""
import re

from .number_words import cardinal_claim_text

_OPERATORS={
    '>':('older than','more than','greater than','over'),
    '<':('younger than','less than','under'),
    '>=':('at least','no less than','not less than','no younger than','not younger than','not under'),
    '<=':('at most','up to','no more than','not more than','no older than','not older than',
          'not over','within','no later than'),
}
_ALIASES={alias:operator for operator,aliases in _OPERATORS.items() for alias in aliases}
_SEPARATOR=r'[\s-]+'
_OPERATOR='|'.join(_SEPARATOR.join(map(re.escape,alias.split()))
                   for alias in sorted(_ALIASES,key=len,reverse=True))
_CONDITION=re.compile(r'\b(?P<operator>'+_OPERATOR+r')(?P<gap>[\s-]+)'
    r'(?P<number>\d+|[A-Za-z]+(?:[\s-]+[A-Za-z]+){0,8}?)'
    r'[\s-]+(?P<unit>years?|months?|weeks?|days?|hours?)\b',re.I)
_ENDPOINT = r'(?:\d{1,4}|[a-z]+(?:-[a-z]+)?)'
_AGE_RANGE = re.compile(rf'\baged (?:between )?(?P<first>{_ENDPOINT}) (?:to|and) '
                        rf'(?P<last>{_ENDPOINT}) (?P<unit>years?|months?|weeks?|days?)\b', re.I)
_ATTRIBUTIVE_BAND = re.compile(rf'(?<![\w-])(?P<first>{_ENDPOINT})-to-(?P<last>{_ENDPOINT})-'
                               r'(?P<unit>year|month|week|day) (?P<noun>[a-z]+)\b', re.I)


def _identity(match: re.Match) -> tuple[str,str,str] | None:
    number=cardinal_claim_text(match['number'])
    if not re.fullmatch(r'\d+',number):return None
    # A spaced minus before a digit is a sign, not compound-word punctuation.
    if match['number'].isdigit() and re.search(r'\s-',match['gap']):return None
    operator=re.sub(r'[\s-]+',' ',match['operator']).casefold()
    return _ALIASES[operator],number,match['unit'].casefold().rstrip('s')


def mask_worded_duration_conditions(text: str,proof: str) -> str:
    """Only notation is reconciled; source population/meaning still needs review."""
    owned={identity for match in _CONDITION.finditer(proof) if (identity:=_identity(match))}
    text = _CONDITION.sub(lambda match:' ' if not re.search(r'\d',match['number'])
                          and _identity(match) in owned else match[0],text)
    def age_band(match):
        first, last = (cardinal_claim_text(match[k].lower()) for k in ('first', 'last'))
        if first.isdigit() and last.isdigit() and int(first) < int(last):
            return first, last, match['unit'].lower().rstrip('s')
    bands = set()
    populations = set()
    for match in _AGE_RANGE.finditer(proof):
        if band := age_band(match):
            bands.add(band)
            noun = re.search(r'\b([a-z]+)\s+$', proof[:match.start()], re.I)
            if noun:
                populations.add((band, noun[1].casefold()))
    text = _AGE_RANGE.sub(lambda m: ' ' if not re.search(r'\d', m[0]) and age_band(m) in bands else m[0], text)
    # An adjectival band must modify the very population named before "aged".
    return _ATTRIBUTIVE_BAND.sub(lambda m: m['noun'] if not re.search(r'\d', m[0])
        and (age_band(m), m['noun'].casefold()) in populations else m[0], text)
