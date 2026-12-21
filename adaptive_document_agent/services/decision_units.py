"""Match explicit numeric units to the observation and its source column."""
import re

from .financial_formatter import currency_from_unit, normalize_currency_symbol


FIGURE = re.compile(
    r'(?P<period>(?<!\w)(?:FY|[1-9]M|1[0-2]M|[HQ][1-4])\s*(?:19|20)\d{2}(?!\w))|'
    r'(?P<currency>(?:RMB|CNY|HK\$|US\$|HKD|USD|GBP|EUR|SGD|AUD|JPY|S\$|[€£])\s*|[A-Za-z]{1,4}\$?|\$)?'
    r'(?P<raw>\d+(?:,\d{3})*(?:\.\d+)?)'
    r'(?:(?P<percent>\s*(?:[%％]|percent\b))|(?P<days>\s*(?:days?\b|天))|'
    r'(?P<multiple>\s*(?:[xX]\b|×|times\b|倍)))?')
_SCALE = re.compile(r'^\s*(?:in\s+)?(thousand|million|billion)s?\b', re.I)
_FACTORS = {'thousand':1000, 'million':10**6, 'billion':10**9}
_UNITS = {'percent':{'%', '％', 'percent', 'percentage'},
          'days':{'day', 'days', '天'}, 'multiple':{'x', '×', 'times', '倍', 'multiple'}}


def factor(suffix):
    match = _SCALE.match(suffix)
    return _FACTORS[match[1].lower()] if match else 1


def display_unit(observation):
    """Raw table digits need their multiplier even when it is printed on a separate line."""
    raw = observation.raw_unit or observation.display_unit
    if observation.unit != 'currency' or observation.unit_scale == 1 or not raw:
        return raw
    bare = raw.strip()
    if not re.fullmatch(r'[a-zA-Z]{1,4}\$?|[¥€£$]', bare):
        return raw
    suffix = next((name for name, value in _FACTORS.items() if value == observation.unit_scale), None)
    return f'{bare} in {suffix}s' if suffix else f'{bare} × {observation.unit_scale:g}'


def figure_kind(match):
    if match['period']:
        return None
    kind = next((unit for unit in _UNITS if match[unit]), None)
    if currency_from_unit(match['currency']):
        if kind:
            raise ValueError(f'Conflicting quantity units in {match[0]!r}.')
        return 'currency'
    return kind


def cell_digits(o):
    """Keep the source spelling and precision. Remove only an explicitly typed suffix."""
    token = FIGURE.fullmatch(o.raw_value.strip())
    if token and figure_kind(token) == o.unit:
        return token['raw']
    return o.raw_value


def currency_matches(o, table, currency, factor):
    """Column metadata, unit caption and normalized observation must agree."""
    j = o.column_id
    currencies = getattr(table, 'column_currencies', [])
    scales = getattr(table, 'column_scales', [])
    column = (currencies[j] if j < len(currencies) else None) or getattr(table, 'default_currency', None)
    scale = (scales[j] if j < len(scales) else None) or getattr(table, 'default_unit_scale', None)
    header = getattr(table, 'unit_header', None) or getattr(table, 'default_raw_unit', None)
    if not header or not column or not scale or not currency or o.unit != 'currency':
        return False
    if not (currency == normalize_currency_symbol(column) == normalize_currency_symbol(o.currency)
            == currency_from_unit(header) == currency_from_unit(o.raw_unit)):
        return False
    for label in (header, o.raw_unit):
        words = re.findall(r'\b(thousand|million|billion)s?\b', label.casefold())
        if len(words) > 1 or (words and _FACTORS[words[0]] != factor):
            return False
    return o.unit_scale == scale == factor


def unit_matches(o, table, match, clause):
    kind = figure_kind(match)
    if kind != o.unit:
        return False
    j = o.column_id
    header = table.headers[j].casefold()
    types = getattr(table, 'column_types', ())
    currencies = getattr(table, 'column_currencies', ())
    role = types[j] if j < len(types) else None
    pct_header = bool(re.search(r'%|％|\bpercent(?:age)?\b',header))
    pct_column = role == 'percentage' or o.dimensions.get('column_role') == 'percentage'
    if kind == 'currency':
        return not (pct_header or pct_column) and currency_matches(
            o, table, currency_from_unit(match['currency']), factor(clause[match.end():]))
    if o.currency or (j < len(currencies) and currencies[j]) or o.unit_scale != 1:
        return False
    unit = (o.raw_unit or o.display_unit or '').strip().casefold()
    if unit not in _UNITS[kind]:
        return False
    row = table.rows[o.row_id].cells[0].casefold()
    if kind == 'percent':
        # A percentage of revenue can sit adjacent to a monetary amount of the same row.
        if pct_header and re.search(r'\bmargin\b', clause, re.I):
            denominator = re.search(r'%\s*of\s+(.+)', header)
            if denominator and denominator[1].strip() not in ('revenue','sales','turnover'):
                return False
        scales = getattr(table, 'column_scales', ())
        if j < len(scales) and scales[j] not in (None, 1):
            return False
        return (pct_header and (pct_column or not role)) or o.raw_value.endswith(('%','％'))
    if pct_header or pct_column:
        return False
    if kind == 'days':
        return bool(re.search(r'\bdays?\b|天', row+' '+header) or o.raw_unit)
    return bool(o.raw_unit or re.search(r'\bratio\b|\btimes\b|\bmultiple\b|倍', row+' '+header))
