"""Identify the stated flow period for each amount without guessing from a bare date."""
import re

from adaptive_document_agent.extraction.period_header_geometry import MONTH_DURATION, month_count


_YEAR = r'(?:19|20)\d{2}'
_MONTH = (r'(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|'
          r'Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)')
_DAY = rf'(?:{_MONTH}\.?\s+\d{{1,2}}|\d{{1,2}}\s+{_MONTH}\.?)'
_DURATION = re.compile(MONTH_DURATION, re.I)
_FLOW = re.compile(
    rf'(?<!\w)(?:(?P<code>FY|[1-9]M|1[0-2]M|[HQ][1-4])\s*|'
    rf'(?P<duration>{MONTH_DURATION}|(?:fiscal\s+)?year)\s+ended\s+(?P<end>{_DAY}),?\s*|'
    rf'(?P<half>first|second)\s+half\s+(?:of\s+)?|'
    rf'(?P<date>{_DAY})[,\s]+)?(?P<year>{_YEAR})(?![\w-])', re.I)


def _key(match, source):
    year = match['year']
    if match['code']:
        return match['code'].upper()+year
    if match['half']:
        return ('6M' if match['half'].lower() == 'first' else 'H2') + year
    if match['date']:
        return None  # A balance date alone cannot establish a duration.
    if match['duration']:
        duration = _DURATION.match(match['duration'])
        # Compare to the actual period caption. 6M alone does not imply June.
        end = re.escape(match['end'])
        if not duration:
            return 'FY'+year if re.search(r'\byear\s+ended\s+' + end + r'\b', source, re.I) else None
        count = month_count(duration[1])
        for caption in _DURATION.finditer(source):
            if month_count(caption[1]) == count and re.match(r'\s+ended\s+'+end+r'\b', source[caption.end():], re.I):
                return f'{count}M{year}'
        return None
    return 'FY'+year


def flow_matches(period, clause, amounts, index, source):
    """Use ordered periods only for a one-to-one list. Never lend years across clauses."""
    without_amounts = list(clause)
    for amount in amounts:
        without_amounts[amount.start():amount.end()] = ' ' * len(amount[0])
    plain = ''.join(without_amounts)
    matches = list(_FLOW.finditer(plain))
    if not matches or len(matches) not in (1, len(amounts)):
        return False
    target = matches[0 if len(matches) == 1 else index]
    if not any(target[name] for name in ('date','duration','code','half')):
        if re.search(r'(?:interim|quarter|months?|half|Q[1-4]|as of|as at)\s+(?:of\s+)?$',
                     plain[:target.start()], re.I):
            return False
    key = _key(target, source)
    # A single duration can govern a list of consecutive year labels, e.g.
    # "six months ended June 30, 2023 and 2024". Never transfer across prose.
    if len(matches) > 1 and index > 0 and not any(
            target[name] for name in ('date','duration','code','half')):
        for n in range(index - 1, -1, -1):
            earlier = matches[n]
            join = clause[earlier.end():matches[n+1].start()]
            if not re.fullmatch(r'\s*(?:,\s*)?(?:and\s+|&\s*|、|及|和)?', join, re.I):
                break
            if earlier['duration'] or earlier['code'] or earlier['half'] or earlier['date']:
                basis = _key(earlier, source)
                if not basis:
                    return False
                key = basis[:-4] + target['year']
                break
    return key == period or (key == 'FY'+period and period.isdecimal())
