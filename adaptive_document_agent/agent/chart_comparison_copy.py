"""Project complete time scopes into chart copy without altering the cited source."""
import re
from datetime import date

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates


_DATE = r'(?:\d{4}-\d{2}-\d{2}|[A-Za-z]+ \d{1,2},? \d{4}|\d{1,2} [A-Za-z]+ \d{4})'
_AS_OF_RANGE = re.compile(
    rf'^For as (?:of|at) (?P<first>{_DATE}) (?P<link>through|to) (?:as (?:of|at) )?'
    rf'(?P<last>{_DATE})(?=, )', re.I)
_WINDOW = r'(?:year|(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\d+) months?) ended'
_ISO_DAY = r'\d{4}-\d{2}-\d{2}'
_DIRECTION = r'(?:rises?|falls?|rose|fell|increases?|decreases?|increased|decreased|declined|grew)'
_NAMED_TURN = re.compile(
    rf'(?P<definition>\b(?:identifying|defining) the measure as (?P<metric>[a-z][a-z -]{{2,64}}))\. '
    rf'The series (?P<first>{_DIRECTION}) from (?P<start>{_DATE}) to (?P<turn>{_DATE}), '
    rf'then (?P<last>{_DIRECTION}) (?:through|to) (?P<end>{_DATE})(?=[.;]|$)', re.I)
_DUPLICATE_ANNUAL_SCOPE = re.compile(
    rf'(^|(?<=[.!?])\s+| — )For the years ended (?P<dates>{_ISO_DAY}(?:, {_ISO_DAY})+), '
    r'the source reports that for the years ended (?P=dates), ', re.I)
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
        # A chart bullet can contain several complete, independently scoped
        # source statements. Only change the preamble of a dated statement.
        start = r'(^|(?<=[.!?])\s+| — )'
        text = re.sub(start + rf'For (as (?:of|at)) (?={_DATE}, )',
                      lambda m: m[1] + m[2].capitalize() + ' ', text, flags=re.I)
        text = re.sub(start + rf'For (?:the )?years ended (?={_DATE}(?:, | and ))',
                      r'\1For the years ended ', text, flags=re.I)
        text = _DUPLICATE_ANNUAL_SCOPE.sub(_one_annual_scope, text)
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


def _one_annual_scope(match):
    try:
        dates = [date.fromisoformat(token) for token in match['dates'].split(', ')]
    except ValueError:
        return match[0]
    periods = [f'{day:%B} {day.day}, {day.year}' for day in dates]
    return match[1] + 'For the years ended ' + ', '.join(periods[:-1]) + ' and ' + periods[-1] + ', the source reports that '


def spell_explicit_flow_dates(text):
    """Spell an already named flow window's exact endpoint, retaining its duration."""
    def spell(match):
        try:
            day = date.fromisoformat(match['day'])
        except ValueError:
            return match[0]
        return f'{match["window"]} {day:%B} {day.day}, {day.year}'
    return re.sub(rf'\b(?P<window>{_WINDOW}) (?P<day>{_ISO_DAY})(?![\w-])', spell, text, flags=re.I)


def display_driver_scopes(paragraphs, drivers, *, legacy=False, speakers=()):
    """Render a complete list of period labels or a bound topic before its attribution."""
    from .reported_source_context import qualified_source_scope
    labels = {qualified_source_scope(driver) for driver in drivers}
    subjects = '|'.join([r'the (?:source|table|company|filing)', *map(re.escape, speakers)])
    def render(text):
        attribution = re.search(r', (the source) ' if legacy else rf', ({subjects}) ', text)
        if not attribution:
            return text
        prefix, separator, body = text[:attribution.start()], attribution[0], text[attribution.end():]
        scope = prefix.removeprefix('For ')
        if '; ' in scope or (not legacy and re.match(rf'(?:the )?{_WINDOW} ', scope, re.I) and ' and ' in scope):
            fields = scope.split('; ') if legacy else re.split(r'; | and ', scope)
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
                return scope + ' — ' + attribution[1][:1].upper() + attribution[1][1:] + ' ' + body
        return text
    return [render(text) for text in paragraphs]


def complete_reporting_subjects(paragraphs, drivers):
    """Carry the publisher's subject across verb-led sentences of the same driver."""
    lines = list(paragraphs)
    for driver in drivers:
        description = getattr(driver, 'description', '')
        if not re.match(r'^(?:Reports|Presents|Attributes|Describes|States|Discloses) ', description):
            continue
        # Match an entire authored description with the attribution already
        # supplied by the publisher. Never rewrite the literal notes appended later.
        body = description[0].lower() + description[1:]
        revised = re.sub(r'(?<=[.!?]) Reports (?=(?:that|a|an|the|net|gross|total|higher|lower)\b)',
                         ' The source reports ', body)
        if revised != body:
            pattern = re.compile(r'(\b[Tt]he source )' + re.escape(body) + r'(?=$|\s)')
            lines = [pattern.sub(lambda m: m[1] + revised, line) for line in lines]
    return lines


def remove_repeated_annual_prefix(paragraphs, drivers):
    """Omit a publisher prefix only when the sentence repeats its topic and every FY."""
    from .reported_source_context import qualified_source_scope
    labels = {qualified_source_scope(d) for d in drivers}

    def concise(line):
        start, separator, claim = line.partition(', the source reports ')
        label = start.removeprefix('For ')
        if not separator or start == label or label not in labels:
            return line
        years = r'FY((?:19|20)\d{2})[–-]FY((?:19|20)\d{2})'
        topic = r'([A-Za-z-]+(?: [A-Za-z-]+){1,5})'
        if m := re.fullmatch(topic + ', ' + years, label):
            subject, first, last = m.groups()
            if not re.match(re.escape(subject) + r'\b', claim, re.I):
                return line
        elif m := re.fullmatch(years + ' ' + topic, label):
            first, last, subject = m.groups()
            # A heading can put the qualified object first. Bind it to the
            # exact opening noun phrase, never just to words elsewhere.
            obj, noun = subject.split(' ', 1)
            pattern = (r'that the ' + re.escape(noun) + r' for (?:[a-z-]+ ){0,4}'
                       + re.escape(obj) + r' (?:was|were|is|are)\b')
            if not re.match(pattern, claim, re.I):
                return line
        else:
            return line
        if not 1 <= int(last) - int(first) <= 9:
            return line
        sentence = re.split(r'[.!?;]', claim, maxsplit=1)[0]
        if re.findall(r'\bFY(\d{4})\b', sentence) != [str(y) for y in range(int(first), int(last)+1)]:
            return line
        return 'The source reports ' + claim

    return [concise(line) for line in paragraphs]


def published_driver_scopes(paragraphs, drivers, *, previous=False):
    lines = [spell_explicit_flow_dates(text) for text in display_driver_scopes(paragraphs, drivers)]
    if previous:
        return lines
    from .reported_source_context import qualified_source_scope
    for driver in drivers:
        label = qualified_source_scope(driver)
        named_topic = re.fullmatch(r"[A-Z][a-z][\w’'& ()/–-]*", label) and ' ' in label
        dated_topic = re.fullmatch(r"((?:19|20)\d{2})(?: to |[–-])((?:19|20)\d{2}) ([A-Za-z][\w’'& ()/-]*)", label)
        if not (named_topic or dated_topic) or re.match(
                r'^(?:as (?:of|at)|from|between|during|since|(?:the )?(?:years?|months?) ended)\b', label, re.I):
            continue
        speaker = re.match(r'^the (?:source|prospectus|filing|company|table|report)\b',
                           getattr(driver, 'description', ''), re.I)
        if not speaker:
            continue
        attribution = speaker[0].lower()
        # Match the author-owned label and speaker together. The publisher
        # sometimes supplied a second subject before a complete source sentence.
        scopes = [label]
        if dated_topic:
            scopes.append(f'{dated_topic[1]}–{dated_topic[2]} {dated_topic[3]}')
        for scope in dict.fromkeys(scopes):
            prefix = r'(?:For ' + re.escape(scope) + r', |' + re.escape(scope) + r' — )'
            pattern = re.compile(r'(^|(?<=[.!?])\s+)' + prefix + r'(?:[Tt]he source )?'
                                 + re.escape(attribution) + r'\b', re.I)
            lines = [pattern.sub(lambda m: m[1] + scope + ' — ' + attribution.capitalize(), line)
                     for line in lines]
    return lines


def source_owned_chart_sentences(paragraphs, drivers):
    """Recover original period wording and already authored subjects after numeric validation."""
    from adaptive_document_agent.services.calendar_claims import restore_coordinated_flow_dates
    lines = list(paragraphs)
    for driver in drivers:
        description = getattr(driver, 'description', '')
        lines = [restore_coordinated_flow_dates(line, description) for line in lines]
        for authored in _NAMED_TURN.finditer(description):
            def explicit_legs(m):
                dates = [literal_calendar_dates(m[key]) for key in ('start','turn','end')]
                if (any(len(d) != 1 for d in dates) or not (min(dates[0]) < min(dates[1]) < min(dates[2]))
                        or any(literal_calendar_dates(authored[key]) != dates[i]
                               for i, key in enumerate(('start','turn','end')))
                        or any(m[key] != authored[key] for key in ('definition','first','last'))):
                    return m[0]
                subject = 'The series for ' + m['metric']
                return (f"{m['definition']}. {subject} {m['first']} from {m['start']} to {m['turn']}. "
                        f"{subject} {m['last']} from {m['turn']} to {m['end']}")
            lines = [_NAMED_TURN.sub(explicit_legs, line) for line in lines]
        # A compound subject can already belong to the author. Only remove
        # the extra publisher-supplied subject immediately before its exact
        # reporting clause, preserving the author's noun phrase and casing.
        speaker = re.match(r"^(the [\w’'-]+(?: [\w’'-]+){0,5}?) "
                           r"(reports?|presents?|characteri[sz]es?|attributes?|describes?|confirmed|stated|explained|noted|disclosed)\b", description, re.I)
        if not speaker:
            # A description that supplies its own noun phrase cannot be the verb
            # of the publisher's "the source". Match the authored opening words
            # so only that driver's displayed clause receives the conjunction.
            opening = re.match(r"^(?:the|an?|our|their|its) [\w’'-]+(?: [\w’'-]+){0,4}", description, re.I)
            if opening:
                clause = opening[0][:1].lower() + opening[0][1:]
                pattern = r'(^|, | — )([Tt]he source) (?=' + re.escape(clause) + r'\b)'
                lines = [re.sub(pattern, r'\1\2 reports that ', line) for line in lines]
            continue
        subject = speaker[1][:1].lower() + speaker[1][1:]
        clause = re.escape(subject + ' ' + speaker[2]) + r'\b'
        lines = [re.sub(r'([,] | — )([Tt])he source (?:reports that )?(?=' + clause + ')',
                        lambda m: m[1], line) for line in lines]
        lines = display_driver_scopes(lines, [driver], speakers=[subject])
        lines = [re.sub(r'( — )' + re.escape(subject) + r'(?= ' + re.escape(speaker[2]) + r'\b)',
                        lambda m: m[1] + speaker[1][:1].upper() + speaker[1][1:], line) for line in lines]
    return lines
