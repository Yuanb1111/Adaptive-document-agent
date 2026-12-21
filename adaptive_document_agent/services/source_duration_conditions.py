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
_AGE_RANGE = re.compile(rf'\b(?P<noun>[a-z]+)\s+aged (?:between )?(?P<first>{_ENDPOINT}) (?:to|and) '
                        rf'(?P<last>{_ENDPOINT}) (?P<unit>years?|months?|weeks?|days?)\b', re.I)
_ATTRIBUTIVE_BAND = re.compile(rf'(?<![\w-])(?P<first>{_ENDPOINT})-to-(?P<last>{_ENDPOINT})-'
                               r'(?P<unit>year|month|week|day) (?P<noun>[a-z]+)\b', re.I)
_TERM_SENTENCE = re.compile(
    r'(?:^|(?<=[.!?])\s+)(?P<subject>(?:the |our )?[a-z][a-z -]{0,65}\b(?:periods?|terms?|windows?)'
    r'(?: [a-z-]+){0,12} (?:is|are) (?:generally |typically |normally )?)'
    r'(?P<range>(?P<low>\d{1,4}) to (?P<high>\d{1,4}) (?:days|weeks|months|years))(?=\.(?:\s|$))', re.I)
_TERM_ENDPOINT = rf'{_ENDPOINT} (?:days?|weeks?|months?|years?)'
_TERM_MODIFIER = re.compile(rf'\bwith (?:a |an |the )?(?:maturity (?:profile|periods?)|'
    rf'payment terms?|repayment periods?|contract terms?) ranging from {_TERM_ENDPOINT} to {_TERM_ENDPOINT}\b', re.I)


_QUALIFIED_YEAR = re.compile(
    r'\b(?:in (?:early |late |mid[- ])|(?:by|at|before|after|until|through) the (?:start|end|beginning) of )'
    r'(?:19|20)\d{2}(?![\w-]|[.,]\d)(?=\s*(?:[.,;:]|$|\b(?:to|when|for|and|with|as|before|after|by)\b))',
    re.I)
_TERM_ADJECTIVE = re.compile(
    r'\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)-(?:year|month|week|day)\b'
    r'(?= [a-z])', re.I)


def mask_literal_timing(description, quotes):
    """Match only time modifiers inside a fully quoted, attributed source sentence."""
    prefix = re.match(r'^(?:states|reports|notes|explains|indicates|discloses) that ', description, re.I)
    if not prefix:
        return description
    sentence = re.split(r'(?<=[.!?])\s+', description[prefix.end():], maxsplit=1)[0]
    if not _QUALIFIED_YEAR.search(sentence) or not any(
            sentence in re.split(r'(?<=[.!?])\s+', ' '.join(q.text.split())) for q in quotes):
        return description
    # Keep all other numbers, amounts, and counts visible to the quantity guard.
    masked = _TERM_ADJECTIVE.sub(' ', _QUALIFIED_YEAR.sub(' ', sentence))
    return description[:prefix.end()] + masked + description[prefix.end()+len(sentence):]


def mask_literal_term_ranges(description, quotes):
    """Bind the whole attributed term sentence, including its subject and qualifications."""
    if _TERM_MODIFIER.search(description):
        # A source can give its term as the final modifier of a sentence
        # containing other measurements. Only the literal named term is exempt.
        owned = set()
        for quote in quotes:
            text = ' '.join(quote.text.split())
            for match in _TERM_MODIFIER.finditer(text):
                if text[:match.start()].rstrip().endswith(',') and re.match(r'\.(?:\s|$)', text[match.end():]):
                    owned.add(match[0].casefold())
        description = _TERM_MODIFIER.sub(lambda m: ' ' if m[0].casefold() in owned else m[0], description)
    if not re.search(r'\d+ to \d+ (?:days|weeks|months|years)\b', description, re.I):
        return description
    for quote in quotes:
        for match in _TERM_SENTENCE.finditer(' '.join(quote.text.split())):
            if int(match['low']) >= int(match['high']):
                continue
            # Indirect speech can omit the issuer's possessive after "with".
            subject = match['subject']
            for form in {subject, re.sub(r'\bwith our ', 'with ', subject, flags=re.I)}:
                phrase = re.escape(form + match['range'])
                owned = re.compile(r'^(?:states|reports|notes|explains|indicates|discloses) that '
                                   + phrase + r'(?=[.;]|$)', re.I)
                description = owned.sub(' ', description)
    return description


def _identity(match: re.Match) -> tuple[str,str,str] | None:
    number=cardinal_claim_text(match['number'])
    if not re.fullmatch(r'\d+',number):return None
    # A spaced minus before a digit is a sign, not compound-word punctuation.
    if match['number'].isdigit() and re.search(r'\s-',match['gap']):return None
    operator=re.sub(r'[\s-]+',' ',match['operator']).casefold()
    return _ALIASES[operator],number,match['unit'].casefold().rstrip('s')


def duration_boundary(text: str, start: int):
    """Parse a single positive literal limit at an already located subject boundary."""
    match = _CONDITION.match(text, start)
    if (not match or not match["number"].isdecimal() or match["number"].startswith("0")
            or not match["gap"].isspace() or not text[match.end("number"):match.start("unit")].isspace()):
        return None
    return match, _identity(match)


def mask_worded_duration_conditions(text: str,proof: str) -> str:
    """Only notation is reconciled; source population/meaning still needs review."""
    owned={identity for match in _CONDITION.finditer(proof) if (identity:=_identity(match))}
    text = _CONDITION.sub(lambda match:' ' if not re.search(r'\d',match['number'])
                          and _identity(match) in owned else match[0],text)
    def age_band(match):
        first, last = (cardinal_claim_text(match[k].lower()) for k in ('first', 'last'))
        if first.isdigit() and last.isdigit() and int(first) < int(last):
            return first, last, match['unit'].lower().rstrip('s')
    # Both word orders must keep the range with its own source population.
    populations = {(band, m['noun'].casefold()) for m in _AGE_RANGE.finditer(proof)
                   if (band := age_band(m))}

    def mask_band(match):
        if not re.search(r'\d', match[0]) and (age_band(match), match['noun'].casefold()) in populations:
            return match['noun']
        return match[0]

    return _ATTRIBUTIVE_BAND.sub(mask_band, _AGE_RANGE.sub(mask_band, text))
