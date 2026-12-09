"""Recognize literal source timing without licensing measured values or new periods."""
import re

from adaptive_document_agent.services.calendar_claims import bound_period_dates,literal_calendar_dates
from adaptive_document_agent.services.number_words import cardinal_claim_text

_YEAR=r'(?:19|20)\d{2}'
_YEARS=rf'{_YEAR}(?:\s*(?:,\s*(?:and\s+)?|and\s+|to\s+|[–-]\s*){_YEAR})*'
_EACH_YEAR_OF = re.compile(rf'\bin each year of\s+(?P<years>{_YEAR}(?:(?:,\s*(?:and\s+)?|\s+and\s+){_YEAR})+)'
                           r'(?!\s*,\s*(?:and\s+)?\d|[.,]\d)(?=\s*[,.;:]|\s*$)', re.I)
_REFERENCE=re.compile(rf'\b(?:in|during|for|from|to|since|until|through|between|and)\s+(?P<years>{_YEARS})'
    r'(?=\s*(?:[,.;:)]|$|\b(?:and|then|as|when|because|due|primarily|mainly|while|during|from|to|for|in|with|onwards?|forward)\b))',re.I)
_YEAR_COMPARISON=re.compile(rf'(?<![\w-]){_YEAR}\s+compared\s+with\s+{_YEAR}'
    r'(?=\s*(?:[,.;:]|$|\b(?:as|when|because|which|while|was|were)\b))',re.I)
_PROVED_YEAR_COMPARISON=re.compile(r'\b(?:in|during|for)\s+(?P<pair>'+_YEAR_COMPARISON.pattern+r')',re.I)
_COMPARED_YEARS = re.compile(rf'\bcompared (?:to|with) (?P<years>{_YEAR}(?: and {_YEAR})+)'
                             r'(?=\s*[,.;:]|\s*$)', re.I)
_DISCUSSION_YEAR = re.compile(rf'^(?P<year>{_YEAR}) (?=[A-Za-z][\w -]*\bdiscussion$)', re.I)
_CAUSAL_PREDICATE=r'(?:contributed|contributes|affected|affects|supported|supports|led|leads)'
_SOURCE_SINCE_YEAR=re.compile(rf'\bsince\s+(?P<year>(?:(?:early|late|mid)[ -])?{_YEAR})(?![.,]\d)'
    rf'(?=\s*(?:[,.;:]|$|\b{_CAUSAL_PREDICATE}\b)|\s+(?:we|they|it|the)\b)',re.I)
_SOURCE_IN_YEAR_BEFORE_PREDICATE=re.compile(rf'\bin\s+(?P<year>{_YEAR})'
    rf'(?=\s+{_CAUSAL_PREDICATE}\b)',re.I)
_LEADING=re.compile(rf'(?:^|(?<=;))\s*(?:(?:For|Within|During|In)\s+)?(?P<years>{_YEARS})'
    r'(?=\s*(?:[,.;:]|$|\band\b))',re.I)
_ENDED=re.compile(r'\b(?:the\s+)?(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[1-9]|1[0-2])'
    r'\s+months?\s+ended\s+(?:19|20)\d{2}-\d{2}-\d{2}\b',re.I)
_ANNUAL_TO_ENDED = re.compile(rf'(?:^|,\s*)(?P<year>{_YEAR})\s*[–—-]\s*(?P<window>{_ENDED.pattern})'
                              r'(?=\s*[,;.]|\s*$)', re.I)
_HORIZON=re.compile(r'\b(?:next|following)\s+(?P<number>\d+)\s+'
    r'(?P<unit>years?|months?|weeks?|days?|hours?)\b',re.I)
_HORIZON_COPY=re.compile(r'\b(?:next|following)\s+'
    r'(?P<number>\d+|[A-Za-z]+(?:[\s-]+[A-Za-z]+){0,6}?)\s+'
    r'(?P<unit>years?|months?|weeks?|days?|hours?)\b',re.I)
_YEAR_EVENT=re.compile(rf'\b(?:the|links?|attributes?|describes?|explains?)\s+(?P<years>{_YEAR})\s+'
    r'(?=(?:(?!(?:interim|annual|fiscal|quarterly|semiannual|half-year|full-year|[A-Za-z]*s)\b)'
    r'[A-Za-z]+[\s-]+){0,5}'
    r'(?:increases?|decreases?|growth|rises?|falls?|declines?|expansions?|reductions?|recover(?:y|ies)|'
    r'slowdowns?|lengthening|prolongation|shortening)\b)',re.I)
_YEAR_REPORT=re.compile(rf'\bthe\s+(?P<years>{_YEAR})\s+'
    r'(?=(?:balance|level|result|figure|position|reporting\s+period)\b|discussion\s*(?:[.,;:]|$))',re.I)
_COORDINATED_TIME = re.compile(
    rf'\b(?:in|during|for)\s+(?P<years>{_YEAR}(?:,\s*{_YEAR})*,?\s+and\s+{_YEAR})'
    r'(?=\s+(?:included|comprised|reflected|consisted|related|arose|resulted|were|had|came)\b)', re.I)
_COORDINATED_EVENT = re.compile(
    rf'\b(?:attributes?|explains?|describes?|links?)\s+(?P<years>{_YEAR})\s+'
    r'(?=[a-z]+(?:-[a-z]+)*\s+and\s+[a-z]+(?:-[a-z]+)*\s+'
    r'(?:increases|decreases|movements|declines|changes)\s+(?:to|in|as|from)\b)', re.I)
_REPORTING_ENDED=re.compile(r'\b(?P<count>\d+)\s+(?P<unit>months?|weeks?|days?|years?)\s+'
    r'ended\s+(?P<date>(?:19|20)\d{2}-\d{2}-\d{2})\b',re.I)
_REPORTING_REFERENCE=re.compile(r'\b(?:during|within|over|for)\s+(?:the\s+)?'
    r'(?P<count>[A-Za-z]+(?:[\s-]+[A-Za-z]+){0,6}?)'
    r'[\s-]+(?P<unit>months?|weeks?|days?|years?)[\s-]+period\b',re.I)
_REPORTING_COMPARISON=re.compile(r'\b(?:in|during|within|over|for)\s+(?:this|the)\s+'
    r'(?P<count>[A-Za-z]+)'
    r'[\s-]+(?P<unit>months?|weeks?|days?|years?)[\s-]+comparison\b',re.I)
_BETWEEN_PERIODS = re.compile(r'\bbetween the (?P<count>[A-Za-z]+|\d+)[ -]'
    r'(?P<unit>month|week|day|year) periods\b', re.I)
_LATEST_MONTHS_PERIOD=re.compile(r'\b(?:in|during|within|over|for)\s+(?:the\s+)?latest\s+'
    r'(?P<count>[A-Za-z]+)[\s-]+(?P<unit>months?)\s+period\b',re.I)
_FISCAL_LABEL=re.compile(r'\b(?:FY|\d{1,2}M|Q[1-4]-?|[12]H-?)(?:19|20)\d{2}E?\b',re.I)
_MONTH_COUNT=r'(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|1[0-2]|[1-9])'
_FIRST_MONTHS=rf'\bfirst\s+(?P<count>{_MONTH_COUNT})\s+months?\s+of\s+(?P<year>{_YEAR})\b'
_OPENING_WINDOW=re.compile(_FIRST_MONTHS,re.I)
_ANNUAL_AND_OPENING=re.compile(rf'(?:^|,\s*)(?P<annual>{_YEAR}(?:,\s*{_YEAR})*)\s+and\s+'
    rf'(?:the\s+)?{_FIRST_MONTHS}(?=\s*[,;.]|\s*$)',re.I)
_OPENING_MOVEMENT=re.compile(rf'\bfirst-(?P<count>{_MONTH_COUNT})-months?(?=\s+'
    r'(?:movement|change|trend)\b)',re.I)


def _opening_windows(text):
    return {(cardinal_claim_text(m['count'].lower()),m['year']) for m in _OPENING_WINDOW.finditer(text)}


def source_date_feedback(scope, description, periods, *, quotes=(), source_pages=()):
    """Identify calendar endpoints the page cannot bind without guessing a reporting date."""
    from adaptive_document_agent.services.calendar_claims import bound_period_dates, literal_calendar_dates
    from .source_table_windows import mask_cited_table_windows
    scope = mask_cited_table_windows(scope, quotes, source_pages)
    description = mask_cited_table_windows(description, quotes, source_pages)
    dates = literal_calendar_dates(scope) | literal_calendar_dates(description)
    missing = sorted(day for day in dates if bound_period_dates(day, periods, mask=True) is None)
    if missing:
        return dict(unbound_calendar_dates=missing, bound_periods=sorted({p for p in periods if p}),
                    correction_rule='Use the exact bound period label for this measure or the annual '
                    'comparison actually printed in its cited passages. A fiscal year alone does not '
                    'establish a month and day. Cite the exact '
                    'date-bearing passage when the original comparison requires that date.')


def description_period_feedback(description, periods, proof):
    """Locate unsupported shorthand without deriving a fiscal year from a date."""
    from adaptive_document_agent.services.calendar_claims import period_identity
    known = {period_identity(p) for p in periods if p}
    missing = sorted({m[0] for m in _FISCAL_LABEL.finditer(description)
                      if period_identity(m[0]) not in known})
    if not missing:
        return {}
    years = {label[-4:] for label in missing if re.fullmatch(rf'FY{_YEAR}', label, re.I)}
    timing = sorted({m[0] for m in _REFERENCE.finditer(' '.join(proof.split()))
                     if m['years'] in years and m[0].lower().startswith(('in ', 'during ', 'for '))})
    return dict(unbound_description_period_labels=missing,
                exact_bound_period_labels=sorted({p for p in periods if p}),
                literal_timing_in_this_proof=timing, semantic_approval=False,
                period_correction='Remove unbound shorthand. A snapshot date or a bare year does not '
                'establish a fiscal label. If the cited text explains this same effect, use its exact '
                'time phrase as a separate clause ending in punctuation. Otherwise retain only directly '
                'supported timing. Do not transfer time labels between measures or between passages.')


def scope_period_feedback(scope,periods):
    """Explain an unbound label without guessing a fiscal/calendar conversion."""
    from adaptive_document_agent.services.calendar_claims import period_identity
    known={period_identity(p) for p in periods if p}
    unknown=sorted({m[0] for m in _FISCAL_LABEL.finditer(scope) if period_identity(m[0]) not in known})
    if not unknown:return None
    return dict(unbound_scope_period_labels=unknown,exact_bound_period_labels=sorted({p for p in periods if p}),
        semantic_approval=False,
        correction_rule='Keep every still-applicable exact_bound_period_label in scope. Replace an '
        'unbound interim shorthand with a complete literal months-ended discussion window only when '
        'this item’s own contiguous proof gives the same duration and end date for the same discussion. '
        'Keep that full phrase verbatim and separate from bound annual or exact-date labels. For any '
        'other unsupported shorthand, or when the proof does not establish that same complete window, '
        'remove the shorthand and keep only genuinely applicable exact bound labels.',
        source_only_timing_rule='A complete literal months-ended phrase in this item’s own proof may '
        'remain in source_context.scope as a source-only discussion window alongside separately stated '
        'bound annual labels. It is not a bound interim-period label. Do not replace the full window with '
        'its end-date snapshot, normalize or abbreviate it to an unbound interim label, or use it to bind '
        'an amount, observation, calculation, or comparison. Any distinct qualitative timing must be '
        'supported by its own exact quote and must describe the same source discussion. Never convert a '
        'dated snapshot into a fiscal/interim label or infer a calendar date from a fiscal label.',
        reviewer_rule='Reviewer requests cannot authorize a missing period binding.')


def mask_reporting_period_references(text,proof,scope,*,labels=()):
    """Reconcile a worded reporting duration with its literal dated source scope.

    A measured cycle duration, another count/unit, or an unspecified end date
    cannot borrow it. No fiscal/interim label is expanded to a calendar date.
    """
    dates=literal_calendar_dates(proof)
    scoped_windows=_opening_windows(scope)
    if len(scoped_windows)==1 and scoped_windows<=_opening_windows(proof):
        count,_=next(iter(scoped_windows))
        text=_OPENING_MOVEMENT.sub(lambda m:' ' if cardinal_claim_text(m['count'].lower())==count
                                   else m[0],text)
    source=cardinal_claim_text(bound_period_dates(proof,dates))
    scope_dates=literal_calendar_dates(scope)&dates
    def duration(match):
        return cardinal_claim_text(match['count']),match['unit'].casefold().rstrip('s')

    source_ends={(duration(m),m['date']) for m in _REPORTING_ENDED.finditer(source) if m['date'] in scope_dates}
    owned={key for key,_ in source_ends}
    text=_REPORTING_REFERENCE.sub(lambda m:' ' if duration(m) in owned else m[0],text)
    scope_text=cardinal_claim_text(bound_period_dates(scope,dates))
    compared_ends={}
    for match in _REPORTING_ENDED.finditer(scope_text):
        key=duration(match)
        if (key,match['date']) in source_ends:
            compared_ends.setdefault(key,set()).add(match['date'])
    # A source can name the first window in full, then refer to the same period
    # in another year. A time adjective on the bound measure is not a new amount.
    same_period = re.compile(r'\b(?:the )?same period in ((?:19|20)\d{2})\b', re.I)
    shared_years = set(same_period.findall(scope_text)) & set(same_period.findall(source))
    paired = {key for key, ends in compared_ends.items() if len(ends) == 2 or
              (len(ends) == 1 and any(year != next(iter(ends))[:4] for year in shared_years))}
    if paired and labels:
        for label in set(labels):
            metric = re.split(r'\s+(?:for|as of|at)\s+', label.strip(), maxsplit=1, flags=re.I)[0]
            if len(metric) < 3 or not re.search(r'(?<!\w)' + re.escape(metric) + r'(?!\w)', source, re.I):
                continue
            adjective = re.compile(r'\bcomparable\s+(?P<count>[A-Za-z]+|\d+)[ -]'
                r'(?P<unit>month|week|day|year)\s+(?P<metric>' + re.escape(metric) +
                r')(?=\s*(?:[,.;:]|$|\b(?:and|or|was|is|were|are)\b))', re.I)
            text = adjective.sub(lambda m:'comparable ' + m['metric'] if duration(m) in paired else m[0], text)
    text=_REPORTING_COMPARISON.sub(lambda m:' ' if
        len(compared_ends.get(duration(m),()))==2 else m[0],text)
    # Both explicitly dated windows must support this reference. Any remaining
    # measured change or count must still pass the independent quantity guard.
    text = _BETWEEN_PERIODS.sub(lambda m: ' ' if
        len(compared_ends.get(duration(m), ())) == 2 else m[0], text)
    # "latest six-month period" is only a reference to an explicitly owned
    # full window when this item's exact scope selects one complete window and
    # that window is the latest matching duration stated in its own proof.
    proof_windows={(duration(match),match['date'])
        for match in _REPORTING_ENDED.finditer(source)}
    def latest_period(match):
        key=duration(match)
        applicable=compared_ends.get(key,set())
        proved={date for candidate,date in proof_windows if candidate==key}
        if len(applicable)==1 and proved and max(proved)==next(iter(applicable)):
            return ' '
        return match[0]
    return _LATEST_MONTHS_PERIOD.sub(latest_period,text)


def mask_source_horizons(text,proof):
    """Only an explicitly future duration with the same source count and unit."""
    source=cardinal_claim_text(proof)
    owned={(m['number'],m['unit'].casefold().rstrip('s')) for m in _HORIZON.finditer(source)}
    return _HORIZON_COPY.sub(lambda m:' ' if
        (cardinal_claim_text(m['number']),m['unit'].casefold().rstrip('s')) in owned
        else m[0],text)


def mask_source_periods(text,proof,*,scope=False,periods=()):
    """Mask only source-owned temporal references; retain other numeric tokens.

    A duration is eligible only as a complete literal months-ended date phrase.
    Bare years need temporal grammar in both source and copy. Neither source
    amounts resembling years nor unknown fiscal/interim labels become periods.
    """
    dates=literal_calendar_dates(proof)
    normalize=lambda value:' '.join(bound_period_dates(value,[*dates,*periods]).split())
    source=normalize(proof)
    words=normalize(text)
    # A list explicitly introduced as calendar years can qualify a disclosure.
    # Require the same ordered list in its own proof, never a numerical table row.
    def listed_years(match):
        return tuple(re.findall(_YEAR, match['years']))
    year_lists = {listed_years(match) for match in _EACH_YEAR_OF.finditer(source)}
    if scope and words.casefold().startswith('each year of '):
        words = 'in ' + words
    words = _EACH_YEAR_OF.sub(lambda match: ' ' if listed_years(match) in year_lists else match[0], words)
    source_references=[*_REFERENCE.finditer(source), *_COORDINATED_TIME.finditer(source)]
    years={year for match in source_references
           for year in re.findall(_YEAR,match['years'])}
    years.update(value[:4] for value in dates)
    source_windows = _opening_windows(source)
    if scope:
        annual_years={p[-4:] for p in periods if re.fullmatch(rf'(?:FY)?{_YEAR}',p,re.I)}
        def annual_to_ended(match):
            for passage in source.split('[Separate literal source passage]'):
                if match['window'].casefold() not in passage.casefold():
                    continue
                stated = {y for ref in _REFERENCE.finditer(passage)
                          for y in re.findall(_YEAR, ref['years'])}
                if match['year'] in stated:
                    return ' '
            return match[0]
        words = _ANNUAL_TO_ENDED.sub(annual_to_ended, words)
        def annual_and_opening(match):
            sequence=set(re.findall(_YEAR,match['annual']))
            window=(cardinal_claim_text(match['count'].lower()),match['year'])
            return ' ' if sequence<=years & annual_years and window in source_windows else match[0]
        words=_ANNUAL_AND_OPENING.sub(annual_and_opening,words)
    words = _OPENING_WINDOW.sub(lambda m: ' ' if
        (cardinal_claim_text(m['count'].lower()), m['year']) in source_windows else m[0], words)
    def year_ref(match):
        if not set(re.findall(_YEAR,match['years']))<=years:return match[0]
        start,end=match.span('years')
        return match[0][:start-match.start()]+' '*(end-start)+match[0][end-match.start():]
    # A source-owned comparison may be repeated in its scope or description.
    # Two unrelated year tokens or counts resembling years supply no pair.
    compared={match['pair'].casefold() for match in _PROVED_YEAR_COMPARISON.finditer(source)}
    words=_YEAR_COMPARISON.sub(lambda match:' ' if match[0].casefold() in compared else match[0],words)
    comparisons = set()
    for match in _COMPARED_YEARS.finditer(source):
        preceding = re.split(r'[.!?;]\s+', source[:match.start()])[-1]
        if _ENDED.search(preceding) or _OPENING_WINDOW.search(preceding) or _REFERENCE.search(preceding):
            comparisons.add(listed_years(match))
    words = _COMPARED_YEARS.sub(lambda m: ' ' if listed_years(m) in comparisons else m[0], words)
    since_years={match['year'].casefold() for match in _SOURCE_SINCE_YEAR.finditer(source)}
    words=_SOURCE_SINCE_YEAR.sub(lambda match:'since ' if match['year'].casefold() in since_years else match[0],words)
    proved_in_year={match['years'] for match in source_references
                    if match[0].casefold().startswith('in ') and re.fullmatch(_YEAR,match['years'])}
    proved_in_year.update(match['year'] for match in _SOURCE_IN_YEAR_BEFORE_PREDICATE.finditer(source))
    if scope:
        words = _DISCUSSION_YEAR.sub(lambda m: '' if m['year'] in proved_in_year else m[0], words)
    words=_SOURCE_IN_YEAR_BEFORE_PREDICATE.sub(lambda match:'in ' if
        match['year'] in proved_in_year else match[0],words)
    # Mask the complete leading range before the general reference rule can
    # consume only its second endpoint after "to".
    if scope:words=_LEADING.sub(year_ref,words)
    # Consume an owned list before the more general reference pattern can
    # consume its first year alone. A quantity followed by a noun stays visible.
    words=_COORDINATED_TIME.sub(year_ref,words)
    words=_COORDINATED_EVENT.sub(year_ref,words)
    words=_REFERENCE.sub(year_ref,words)
    words=_YEAR_EVENT.sub(year_ref,words)
    words=_YEAR_REPORT.sub(year_ref,words)
    def quoted_window(match):
        window = re.sub(r'^the\s+', '', match[0], flags=re.I)
        return ' ' if re.search(r'\b' + re.escape(window) + r'\b', source, re.I) else match[0]
    words=_ENDED.sub(quoted_window,words)
    from adaptive_document_agent.services.calendar_claims import mask_bound_month_years
    words=mask_bound_month_years(words,[*periods,*dates],proof)
    return words
