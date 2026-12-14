"""Project validated chart evidence into reader-facing captions and table rows."""
from collections import defaultdict
import re

from adaptive_document_agent.services.calendar_claims import literal_calendar_dates


_DURATION = r'(?:[a-z]+|\d+) months? ended|years? ended'
_SPELLED_END = re.compile(rf'\b(?P<duration>{_DURATION}) (?P<date>(?:[a-z]+ \d{{1,2}},? |\d{{1,2}} [a-z]+ )(?:19|20)\d{{2}})\b', re.I)
_ISO_END = re.compile(rf'\b(?P<duration>{_DURATION}) (?P<date>\d{{4}}-\d{{2}}-\d{{2}})\b', re.I)


def reader_periods(text, drivers):
    """Restore a dated window's original spelling after numeric validation."""
    if not _ISO_END.search(text):
        return text
    originals = {}
    for driver in drivers:
        for quote in driver.proof_quotes:
            for match in _SPELLED_END.finditer(' '.join(quote.text.split())):
                for date in literal_calendar_dates(match['date']):
                    originals.setdefault((match['duration'].casefold(), date), match['date'])
    def restore(match):
        date = originals.get((match['duration'].casefold(), match['date']))
        return match['duration'] + ' ' + date if date else match[0]
    return _ISO_END.sub(restore, text)


def reader_balance(text, observations, source_rows, *, legacy_order=False):
    """Print one bound balance as amount, date and assurance, including legacy captions."""
    from .chart_series_context import _source_literal
    from adaptive_document_agent.services.presentation_labels import qualify_heading
    if not legacy_order and re.search(r' — \d{4}-\d{2}-\d{2}', text):
        from datetime import date as calendar_date
        by_id = {r['id']: r for r in source_rows}
        stamps = {f'{item.period} ({item.audited_status})' for item in observations
                  if item.period and item.audited_status in {'audited', 'unaudited'}}
        for obs in observations:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', obs.period or '') or obs.id not in by_id:
                continue
            value = _source_literal(by_id[obs.id], obs)
            if not value or obs.period not in literal_calendar_dates(obs.period):
                continue
            status = f' ({obs.audited_status})' if obs.audited_status in {'audited', 'unaudited'} else ''
            label = qualify_heading(obs.metric_original, [obs])
            original = f'{label} — {obs.period}{status}: {value}.'
            when = calendar_date.fromisoformat(obs.period)
            replacement = f'{label} — {value} as of {when:%B} {when.day}, {when.year}{status}.'
            # An older compiled page can place this balance directly after
            # another column's assurance. Keep that assurance with its period.
            for stamp in stamps:
                boundary = r'(?<![\w.-])' + re.escape(stamp + ' ' + original) + r'(?=\s|$)'
                text = re.sub(boundary, lambda _: stamp + '. ' + original, text)
            text = re.sub(r'(^|(?<=[.!?])\s+)' + re.escape(original) + r'(?=\s|$)',
                          lambda m: m[1] + replacement, text)
    dates = dict.fromkeys(re.findall(r'\b(\d{4}-\d{2}-\d{2}) \((audited|unaudited)\)', text))
    for date, status in dates:
        owners=[o for o in observations if o.period==date]
        if len(owners)!=1 or owners[0].audited_status!=status:
            continue
        observation=owners[0]
        row=next((r for r in source_rows if r['id']==observation.id),None)
        value=_source_literal(row,observation) if row else None
        if not value:
            continue
        label=qualify_heading(observation.metric_original,owners)
        stamp = f'{date} ({status})'
        legacy = f'{label} as of {stamp}: {value}'
        pattern = r'(^|(?<=[.!?])\s+)(?:' + re.escape(legacy) + '|' + re.escape(stamp) + r')(?=\.(?:\s|$)|$)'
        display = legacy if legacy_order else f'{label}: {value} as of {stamp}'
        text = re.sub(pattern, lambda m: m[1] + display, text)
    return text


_FLOW_PAIR = re.compile(r'\bfrom (?P<kind>FY|(?:1[0-2]|[1-9])M)(?P<first>(?:19|20)\d{2}) '
                        r'to (?:the same period in )?(?P=kind)(?P<last>(?:19|20)\d{2})(?![\w-])', re.I)
_BALANCE_RANGE = re.compile(r'^For as (?:of|at) (\d{4}-\d{2}-\d{2}) (?:through|to) '
                            r'(\d{4}-\d{2}-\d{2})(?=, )', re.I)


def reader_driver_windows(paragraphs, drivers, observations, result):
    """Use only a complete, uniquely owned statement and its own cited table."""
    from datetime import date
    from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS
    from adaptive_document_agent.services.calendar_claims import _MONTHS, bound_period_dates
    from .reported_source_context import qualified_source_statement
    from .source_table_windows import cited_table_windows
    if result is None or not any(_FLOW_PAIR.search(p) or _BALANCE_RANGE.match(p) for p in paragraphs):
        return paragraphs
    periods = [o.period for o in observations if o.period]
    owners = defaultdict(list)
    for driver in drivers:
        dates = literal_calendar_dates(driver.proof_text)
        statement = bound_period_dates(qualified_source_statement(driver), [*periods, *dates])
        owners[complete_attribution(reader_periods(statement, drivers))].append(driver)

    def spell(day):
        dt = date.fromisoformat(day)
        return f'{_MONTHS[dt.month - 1]} {dt.day}, {dt.year}'

    def render(text):
        if len(owners[text]) != 1 or not (_FLOW_PAIR.search(text) or _BALANCE_RANGE.match(text)):
            return text
        windows = cited_table_windows(owners[text][0].proof_quotes, result.document.pages)
        def pair(m):
            kind = m['kind'].upper()
            ends = [{day for k, day in windows if k == kind and day[:4] == year}
                    for year in (m['first'], m['last'])]
            if any(len(days) != 1 for days in ends) or any(
                    kind + year not in periods for year in (m['first'], m['last'])):
                return m[0]
            prefix = 'the year ended '
            if kind != 'FY':
                count = int(kind[:-1])
                word = next(w for w, n in MONTH_COUNTS.items() if n == count)
                prefix = f"the {word} {'month' if count == 1 else 'months'} ended "
            return 'from ' + ' to '.join(prefix + spell(next(iter(days))) for days in ends)
        def balance(m):
            if all(day in periods and ('as_of', day) in windows for day in m.groups()):
                return f'From {spell(m[1])} through {spell(m[2])}'
            return m[0]
        return _BALANCE_RANGE.sub(balance, _FLOW_PAIR.sub(pair, text))
    return [render(p) for p in paragraphs]


def complete_attribution(text):
    """Keep the same reporting subject when a second predicate starts its own clause."""
    if not re.match(r'^For .+?, the source (?:reports|states|notes|describes|explains|attributes)\b', text):
        return text
    text = re.sub(r'\.\s+Attributes (?=(?:the|this|that|its|an?|both|these|those) [^.]+?\bto\b)',
                  '. The source attributes ', text)
    return re.sub(r';\s+(?=(?:attributes|describes|reports|notes|explains|identifies|states)\b)',
                  '; the source ', text)


def original_period_paragraphs(paragraphs, drivers, observations, result):
    """Reproduce the published paragraphs from before comparison wording was normalized."""
    return reader_driver_windows([reader_periods(part, drivers) for part in paragraphs],
                                 drivers, observations, result)


def reader_copy(message, paragraphs, drivers, observations, source_rows, *, result=None, legacy_scopes=False,
                signed_cash_caption=False, rate_proofs=None):
    from .chart_comparison_copy import reader_comparisons, published_driver_scopes, source_owned_chart_sentences
    from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions
    if result is not None and not legacy_scopes:
        from .chart_rate_attribution import corroborated_chart_rate
        message = corroborated_chart_rate(message, drivers, observations, result, proofs=rate_proofs)
    message=reader_balance(reader_periods(message,drivers),observations,source_rows)
    if result is not None and not legacy_scopes and not signed_cash_caption:
        from .chart_series_context import reader_cash_use
        message=reader_cash_use(message,observations,source_rows,result)
    message=expand_bound_flow_captions(message,observations,result)
    parts = [complete_attribution(reader_periods(part, drivers)) for part in paragraphs]
    displayed = reader_driver_windows(parts, drivers, observations, result)
    # Calls without a result reconstruct the exact earlier publication in
    # order to check existing plan bindings. Only current copy gets new scope wording.
    parts = [reader_comparisons(part, named_periods=result is not None) for part in displayed]
    if result is not None and not legacy_scopes:
        parts = source_owned_chart_sentences(published_driver_scopes(parts, drivers), drivers)
        from .chart_security_disclosure import restore_security_disclosures
        parts = restore_security_disclosures(parts, drivers, result)
    return message, parts


def bound_reader_copy(message, paragraphs, drivers, observations, source_rows, result, *, notes=(), note_rows=None,
                      previous_paragraphs=None, protected_notes=(), context_evidence=()):
    """Bind any separately disclosed cell used by the final caption to its slide."""
    proofs = []
    message, paragraphs = reader_copy(message, paragraphs, drivers, observations, source_rows,
                                      result=result, rate_proofs=proofs)
    ids = {o.id for o in observations}
    ids.update(p['reported_observation_id'] for p in proofs if 'reported_observation_id' in p)
    if len(ids) > 40:
        raise ValueError('The published comparison exceeds the 40-row slide limit')
    from .chart_comparison_copy import complete_reporting_subjects, remove_repeated_annual_prefix
    original = paragraphs
    paragraphs = complete_reporting_subjects(remove_repeated_annual_prefix(original, drivers), drivers)
    # Previously verified literal edits must still see their original target.
    targets = [n.get('replaces') if isinstance(n, dict) else n.replaces for n in (notes or protected_notes)]
    if any(target and any(target in p for p in original) and not any(target in p for p in paragraphs)
           for target in targets):
        paragraphs = original
    if (previous_paragraphs is not None and original != paragraphs
            and all(not target or any(target in p for p in original) for target in targets)):
        if notes:
            from .review_source_notes import with_source_notes
            original, _ = with_source_notes(original, ids, notes, result, drivers, observations,
                                            context_evidence=context_evidence)
        previous_paragraphs.extend(original)
    if notes:
        from .review_source_notes import with_source_notes
        paragraphs, ids = with_source_notes(paragraphs, ids, notes, result, drivers, observations,
                                            bullet_rows=note_rows, context_evidence=context_evidence)
        if any(c.bound_closing_dates for c in getattr(result, 'charts', ())):
            from .closing_comparison import project_comparison
            message, paragraphs = project_comparison(result, observations, message, paragraphs, drivers, notes)
    return message, paragraphs, ids


def distinct_table_rows(observations):
    """Collapse fully repeated physical series only in the editable table display."""
    series = defaultdict(list)
    for obs in observations:
        series[obs.effective_table_id, obs.row_id].append(obs)
    def identity(group):
        cells = {}
        for o in group:
            labels={e.row_label for e in o.evidence if e.table_id==o.effective_table_id and e.row_label}
            if len(labels)!=1 or not o.period or o.period in cells or o.value is None or not o.raw_value:
                return None
            label=labels.pop()
            dimensions=dict(o.dimensions)
            dimensions.pop('table_context', None)
            section=dimensions.pop('section', None)
            categories=dict(o.category_dimensions)
            if label==o.metric_original:
                parent=section
            elif label==dimensions.get('category')==categories.get('category') and section is None:
                parent=o.metric_original
                del dimensions['category'], categories['category']
            else:
                return None
            if not parent:
                return None
            cells[o.period]=(parent,label,o.entity,o.currency,o.unit,o.unit_scale,o.raw_unit,o.raw_value,
                o.value,o.audited_status,tuple(sorted(dimensions.items())),tuple(sorted(categories.items())))
        return cells
    proved=[(key,identity(group)) for key,group in series.items() if key[0] and key[1] is not None]
    repeated=set()
    for key, cells in proved:
        if not cells or len(cells)<2:
            continue
        covering=[other for other,more in proved if more and key[0]!=other[0] and cells.keys()<more.keys()
                  and all(more[period]==value for period,value in cells.items())]
        if len(covering)==1:
            repeated.add(key)
    return [o.id for o in observations if (o.effective_table_id,o.row_id) not in repeated]
