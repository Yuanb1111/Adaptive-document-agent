"""Project complete time scopes into chart copy without altering the cited source."""
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates


_DATE = r'(?:\d{4}-\d{2}-\d{2}|[A-Za-z]+ \d{1,2},? \d{4}|\d{1,2} [A-Za-z]+ \d{4})'
_AS_OF_RANGE = re.compile(
    rf'^For as (?:of|at) (?P<first>{_DATE}) (?P<link>through|to) (?:as (?:of|at) )?'
    rf'(?P<last>{_DATE})(?=, )', re.I)
_WINDOW = r'(?:year|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d+) months?) ended'
_SCOPE = re.compile(rf'^For (?:the )?(?P<first>{_WINDOW}) (?P<date>{_DATE})'
                    rf'(?: (?P<link>to|through) (?:the )?(?P<last>{_WINDOW}) (?P<end>{_DATE}))?(?=, )', re.I)
_REPEATED_LEG = re.compile(
    rf'\b(?P<verb>increased|decreased|declined|rose|fell|grew|dropped) from the (?P<window>{_WINDOW}) '
    rf'(?P<start>{_DATE}) to (?P<middle>the (?P=window) (?P<turn>{_DATE}))'
    rf'(?P<link>,? (?:and |then |and then )(?:further )?(?P=verb)) to the (?P=window) (?P<end>{_DATE})\b', re.I)


def reader_comparisons(text, *, named_periods=True):
    """Remove a duplicate introductory preposition and repeat an explicit shared endpoint."""
    text = _AS_OF_RANGE.sub(r'From \g<first> \g<link> \g<last>', text)
    if named_periods:
        text = re.sub(r'^For ((?:Track Record|Review|Reporting|Forecast|Reference) Period)(?=, )',
                      r'During the \1', text, flags=re.I)
    text = re.sub(r'^For (from|as of|as at|between|since|throughout|during|within)\s+',
                  lambda m: m[1].capitalize() + ' ', text, flags=re.I)

    def scope(m):
        first = f"the {m['first'].lower()} {m['date']}"
        if not m['last']:
            return 'For ' + first
        return f"From {first} {m['link']} the {m['last'].lower()} {m['end']}"

    def repeat(m):
        dates = [literal_calendar_dates(m[key]) for key in ('start', 'turn', 'end')]
        if not all(len(values) == 1 for values in dates):
            return m[0]
        days = [next(iter(values)) for values in dates]
        if not days[0] < days[1] < days[2] or len({day[5:] for day in days}) != 1:
            return m[0]
        offset = m.end('link') - m.start()
        return m[0][:offset] + ' from ' + m['middle'] + m[0][offset:]

    return _REPEATED_LEG.sub(repeat, _SCOPE.sub(scope, text))


def display_driver_scopes(paragraphs, drivers):
    """Render a complete list of period labels or a bound topic before its attribution."""
    from .reported_source_context import qualified_source_scope
    labels = {qualified_source_scope(driver) for driver in drivers}
    def render(text):
        prefix, separator, body = text.partition(', the source ')
        if not separator:
            return text
        scope = prefix.removeprefix('For ')
        if '; ' in scope:
            fields = scope.split('; ')
            windows = [re.fullmatch(rf'(?:the )?({_WINDOW}) ({_DATE})', f, re.I) for f in fields]
            dates = [re.fullmatch(rf'as (?:of|at) ({_DATE})', f, re.I) for f in fields]
            if all(windows) and all(literal_calendar_dates(m[2]) for m in windows):
                parts = [f'the {m[1].lower()} {m[2]}' for m in windows]
                start = 'For '
            elif all(dates) and all(literal_calendar_dates(m[1]) for m in dates):
                parts = [m[1] for m in dates]
                start = 'For the reporting dates '
            else:
                return text
            joined = ' and '.join(parts) if len(parts) == 2 else ', '.join(parts[:-1]) + ', and ' + parts[-1]
            return start + joined + separator + body
        if prefix.startswith('For ') and scope in labels:
            if re.match(r'^upon\s', scope, re.I):
                return 'Upon' + scope[4:] + separator + body
            # A generated heading may be a proper name. Display the exact
            # label on its own instead of guessing its article or casing.
            if re.fullmatch(r"[A-Z][a-z][\w’'& ()/-]*", scope) and ' ' in scope:
                return scope + ' — The source ' + body
        return text
    return [render(text) for text in paragraphs]
