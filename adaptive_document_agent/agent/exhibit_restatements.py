"""Bind repeated display facts without authorizing arbitrary prose about the same date."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import re

from adaptive_document_agent.services.calendar_claims import bound_period_dates, normalized_chinese_dates
from adaptive_document_agent.services.qualification_terms import numeric_view
from .exhibit_latest_assurance import latest_statement
from .exhibit_subject import decision_view


def _period(label):
    label = normalized_chinese_dates(label or '')
    return bound_period_dates(label, [label])


def _period_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        if row['period']:
            groups[_period(row['period'])].append(row)
    return groups


def _mark(rows):
    statuses = {r['assurance'] for r in rows}
    if len(statuses) == 1 and statuses <= {'audited', 'unaudited'}:
        return next(iter(statuses))


def exhibit_assurance(rows, *, legacy=False, covered=()):
    marked = [(group[0]['period'], status) for period, group in _period_rows(rows).items()
              if period not in covered and (status := _mark(group))]
    if legacy:
        return ', '.join(f'{period} ({status})' for period, status in marked)
    groups = defaultdict(list)
    for period, status in marked:
        groups[status].append(period)

    def periods(values):
        return ', '.join(values[:-1]) + ' and ' + values[-1] if len(values) > 1 else values[0]
    return ' '.join(f'The figures for {periods(values)} are {status}.' for status, values in groups.items())


@dataclass(frozen=True)
class BoundCopy:
    captions: tuple[str, ...]
    evidence: list[dict]
    problems: list[str]

    def message(self, narrative):
        if self.problems:
            raise ValueError(' '.join(self.problems))
        return ' '.join(part for part in (narrative, *self.captions) if part)


_START = r'(?:^|(?<=[.;!?。；！？]))\s*'
_END = r'(?=\s*(?:$|[;!?。；！？]|\.(?!\w)))'
_STATUS_END = r'(?=\s+and\s+(?:does|do|did|includes?|excludes?|reflects?|covers?)\b|' + _END + ')'
_FIGURE = r'(?:figures?|balances?|amounts?|results?|data)'
_STATUS = re.compile(r'\b(?:is|are|was|were|remains?)\s+(?:not\s+)?(?:un)?audited\b|'
                     r'\(\s*(?:un)?audited\s*\)|(?:未|已)(?:经|經)?(?:审计|審計)', re.I)


def _subjects(rows):
    """A generic figure can refer to one series only, never to a choice among peers."""
    return {(r['metric'].casefold(), r.get('entity'), str(sorted(r.get('dimensions', {}).items())),
             str(sorted(r.get('categories', {}).items())),
             r.get('unit'), r.get('scale'), r.get('currency')) for r in rows}


def _patterns(period, group, single_series, latest):
    """Positive, complete predicates only. A period in a forecast is not a citation."""
    if not all(r.get('pages') for r in group):
        return
    if not re.fullmatch(r'(?:\d{4}-\d{2}-\d{2}|FY\d{4}|(?:[1-9]|1[0-2])M\d{4})', period):
        return
    if '-' in period:
        try:
            date.fromisoformat(period)
        except ValueError:
            return
    when = re.escape(period)
    time = r'(?:as of|at|on|for)' if '-' in period else 'for'
    metric = re.escape(group[0]['metric'].strip())
    if not metric:
        return
    if status := _mark(group):
        if single_series and len(group) == 1:
            label = rf'(?:{metric}(?:\s+{_FIGURE})?|(?P<generic>{_FIGURE}))'
            predicate = rf'\s+(?:is|are|was|were)\s+{status}' + _STATUS_END
            yield 'assurance', rf'(?:the\s+)?{when}\s+{label}' + predicate
            yield 'assurance', rf'(?:the\s+)?{label}\s+{time}\s+{when}' + predicate
            if latest:
                yield 'latest_assurance', rf'(?:the\s+)?latest\s+{label}' + predicate
            yield 'assurance', rf'(?:the\s+)?{when}\s+\({status}\)' + _END
            cn = r'未(?:经|經)?(?:审计|審計)' if status == 'unaudited' else r'已(?:经|經)?(?:审计|審計)'
            yield 'assurance', (rf'(?:截至|于|於)?{when}(?:的)?(?:{metric})?'
                                rf'(?:数据|數據|余额|餘額|金额|金額)?(?:为|為)?{cn}' + _END)
        # The complete generated group caption is also valid on a multi-series chart.
        yield 'assurance', rf'the figures for {when} are {status}' + _END
    # No amount may borrow a period, sign, currency or scale from another row.
    if len(group) == 1 and group[0].get('amount_literal'):
        value = re.escape(group[0]['amount_literal'])
        yield 'value', (rf'(?:the\s+)?{metric}\s+{time}\s+{when}'
                        rf'\s+(?:is|was|were|are)\s+{value}' + _END)


def bind_display_copy(fields, rows, comparison='', rate='', *, narrative=None):
    """Account for each repeated atom, then reject unowned residuals independently.

    Only the check buffer is masked. Original wording still passes through the
    complete page, directional, numeric and source-context validators.
    """
    groups = _period_rows(rows)
    single = len(_subjects(rows)) == 1
    latest = None
    if single and groups and not comparison and all(row.get('period') for row in rows):
        try:
            latest = max(date.fromisoformat(period) for period in groups).isoformat()
        except ValueError:
            pass  # Mixed windows and fiscal labels have no inferred closing date.
    covered, repeated = set(), set()
    facts, problems = [], []
    captions = {'assurance': exhibit_assurance(rows), 'comparison': comparison, 'rate': rate}
    for field, original in fields.items():
        text = decision_view(original, narrative, rows) if field == 'judgment' else original
        if field == 'qualification' and narrative and narrative.limits:
            text = numeric_view(original, narrative, qualification=True)
            for limit in narrative.limits:
                facts.append(dict(field=field, kind='duration_limit', literal=limit.predicate.text,
                                  pages=[limit.evidence[0].page], binding=limit.record()))
        if field == 'qualification' and not comparison and text == original:
            statement = latest_statement(fields, narrative, rows, single)
            if statement:
                facts.append(statement)
                text = text[:statement['start']] + ' ' + text[statement['end']:]
        for kind, literal in captions.items():
            if not literal or (kind == 'assurance' and not all(r.get('pages') for r in rows)):
                continue
            exact = re.compile(_START + re.escape(literal) + r'(?=$|\s)')
            if exact.search(text):
                facts.append(dict(field=field, kind=kind, literal=literal))
                repeated.add(kind)
                text = exact.sub('.', text)
        text = bound_period_dates(normalized_chinese_dates(text), groups)
        for period, group in groups.items():
            for kind, pattern in _patterns(period, group, single, period == latest):
                def record(m):
                    # An unnamed "figure" following a separate subject cannot
                    # borrow the chart's status just because the date matches.
                    if m.groupdict().get('generic') and text[:m.start()].endswith(';'):
                        prior = re.split(r'[.;!?]', text[:m.start()-1])[-1].strip()
                        if not re.match(r'(?:the\s+)?' + re.escape(group[0]['metric']) + r'(?!\w)', prior, re.I):
                            return m[0]
                    if kind == 'assurance':
                        covered.add(period)
                    facts.append(dict(field=field, kind=kind, period=period, literal=m[0].strip(),
                                      pages=sorted({p for row in group for p in row['pages']})))
                    return ' '
                text = re.sub(_START + pattern, record, text, flags=re.I)
        if issue := _STATUS.search(text):
            problems.append(f'{field}: unbound assurance {issue[0]!r}. Verify the metric, complete '
                            'period and unanimous row status, or leave the generated caption in place.')
        if token := re.search(r'\d[\d.,%-]*', text):
            problems.append(f'{field}: unbound numeric or period token {token[0]!r}. '
                            'A matching date or number alone cannot support a different assertion.')
    captions['assurance'] = exhibit_assurance(rows, covered=covered)
    return BoundCopy(tuple(s for name, s in captions.items() if s and name not in repeated),
                     facts, problems)
