"""Build per-exhibit period choices from displayed observations, before authoring."""
from collections import defaultdict
from datetime import date
from itertools import combinations
import re
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, create_model

from adaptive_document_agent.document_model.series import canonical_series_partition_key, period_sort_key
from adaptive_document_agent.validation.claim_validator import are_observations_compatible
from adaptive_document_agent.validation.flow_date_notation import _column_closing
from .chart_operating_timing import OPERATING_WINDOW, bound_operating_window


CONTEXT = 'the reported measure'
_PERIOD_EVIDENCE = (
    ' When the source explains a movement but no valid pair exists, use the one disclosed period '
    'and explain its reported cause without inventing a baseline. Never borrow dates from another finding, adjacent prose, '
    'or a different series. Never turn an annual observation into a matching interim period. '
    'The renderer prints the selected scope. Keep dates, reporting labels, previous-period and '
    'year-on-year references out of the description. For seasonal causes prefer the qualitative '
    'activity and its seasonality. A half or quarter may qualify an operating cause only if the '
    'same cited sentence states the selected endpoint, measure, cause and timing together. '
    'Keep the source activity and timing together. If only the end is explained, select the '
    'single endpoint for that cause. Never treat the operating time '
    'as a reporting window or comparison. If the source does not support the chosen '
    'scope and attribution together, omit that driver. Do not change the measure or reason.'
)
PERIOD_RULES = (
    ' For every driver select a scope value verbatim from this finding’s driver_periods. Only comparisons '
    'may name two endpoints. Each single_period is a standalone observation. For definitions or mechanisms '
    'without a period copy the caption stored under context_only.' + _PERIOD_EVIDENCE
)
FACT_PERIOD_RULES = (
    ' Each entry in this finding’s driver_periods has a scope object and a reader label. Select by '
    'meaning and copy only the complete scope object. Use kind context for a definition or background '
    'without a period. A single option names one displayed observation. A comparison option names a '
    'validated pair in chronological order. For a cause select a single or comparison option. For a '
    'related effect copy its component’s scope. Never compose dates or invent option IDs. Python '
    'supplies the display label.' + _PERIOD_EVIDENCE
)


def _coordinate(o, pages, cache):
    """Return the comparable axis and a chronological key, never an inferred date."""
    label = o.period
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', label):
        try:
            date.fromisoformat(label)
        except ValueError:
            return None
        if o.period_type in {'fiscal_year','annual_flow','interim_flow','interim_period'}:
            return None
        return 'date', label
    m = re.fullmatch(r'(FY|(?:[1-9]|1[0-2])M|Q[1-4]|H[12])?\s*((?:19|20)\d{2})', label, re.I)
    if not m or o.period_type in {'balance_sheet_date', 'point_in_time'}:
        return None
    basis, year = (m[1] or 'year').upper(), m[2]
    declared = (o.period_basis or '').upper()
    if declared not in {'', 'GENERIC', basis} and not (basis == 'YEAR' and declared == 'FY'):
        return None
    if basis == 'YEAR' and o.period_type not in {'fiscal_year','annual_flow'}:
        return None
    if basis.endswith('M'):
        if o.period_type in {'fiscal_year', 'annual_flow'}:
            return None
        # A disagreement with the physical column must not be hidden by a
        # separately supplied end date.
        physical = _column_closing(o.model_copy(update={'period_end':None}),
                                   int(basis[:-1]), year, pages, cache)
        if physical and o.period_end and physical != o.period_end:
            return None
        closing = physical or o.period_end
        if not closing:
            # A month count alone cannot distinguish opening and rolling windows.
            return ('single', label), year
        try:
            end = date.fromisoformat(closing)
        except ValueError:
            return None
        if str(end.year) != year:
            return None
        basis = (basis, end.month, end.day)
    elif basis in {'FY','YEAR'} and o.period_type in {'interim_flow','interim_period'}:
        return None
    elif o.period_end:
        try:
            end = date.fromisoformat(o.period_end)
        except ValueError:
            return None
        basis = (basis, end.month, end.day)
    return basis, year


def driver_periods(result, primary, companions=(), *, evidence=None):
    """Never combine a primary series with a separately displayed companion series."""
    pages = {p.page_number:p for p in result.document.pages}
    by_id = {o.id:o for o in result.observations}
    return _periods((primary, companions), by_id, pages, evidence)


def check_period_groups(label, groups, observations, pages):
    """Reissue each candidate against current cells, with the same eligibility and pairing checks."""
    if not groups or observations is None:
        return
    physical = {p.page_number:p for p in pages}
    for group in groups:
        if any(oid not in observations or observations[oid].id != oid for oid in group):
            raise ValueError("Missing displayed period row")
        current = {}
        _periods((group,), observations, physical, current)
        if current.get(label) != [group]:
            raise ValueError("Stale or incompatible displayed period rows")


def _periods(populations, by_id, pages, evidence):
    if evidence is not None:
        evidence.clear()
    labels, pairs, cache = set(), set(), {}
    for ids in populations:
        groups = defaultdict(lambda: defaultdict(list))
        for oid in sorted(set(ids)):
            o = by_id[oid]
            if (not o.period or o.value is None or not o.evidence or o.validation_status != 'valid'
                    or o.anomaly_notes or not o.raw_value.strip()):
                continue
            coord = _coordinate(o, pages, cache)
            if coord is None:
                continue
            axis, key = coord
            labels.add(o.period)
            if evidence is not None:
                evidence.setdefault(o.period, []).append((o.id,))
            group = (canonical_series_partition_key(o), o.metric_original.casefold(), o.unit,
                     o.currency, o.unit_scale, o.dimensions.get('column_role'), axis)
            groups[group][key].append(o)
        # Only grant a pair shared by the complete displayed population on
        # this axis. Identical year labels from different rows never join.
        by_axis = defaultdict(list)
        for group, dated in groups.items():
            unique = [items[0] for _,items in sorted(dated.items()) if len(items)==1]
            valid = {(left.period, right.period): (left.id, right.id)
                     for left,right in combinations(unique, 2) if are_observations_compatible(left, right)[0]}
            by_axis[group[-1]].append(valid)
        for options in by_axis.values():
            common = set.intersection(*(set(group) for group in options))
            pairs.update(common)
            if evidence is not None:
                for pair in sorted(common):
                    label = " to ".join(pair)
                    evidence.setdefault(label, []).extend(group[pair] for group in options)
    paired = {p for pair in pairs for p in pair}
    return dict(single_periods=sorted(labels,key=period_sort_key),
                comparisons=[f'{a} to {b}' for a,b in sorted(pairs)],
                standalone_only=sorted(labels-paired,key=period_sort_key), context_only=CONTEXT)


def choices(options):
    return (*options['single_periods'], *options['comparisons'], options['context_only'])


def scoped_driver_schema(base, ref, options):
    if options is None:
        return base
    scope = (Literal.__getitem__(choices(options)),Field(description=
             'Select one allowed scope for this finding only. Do not compose dates.'))
    if 'wording' in base.model_fields:
        return create_model(f'BoundDriver_{ref}', __base__=base, scope=scope)
    return create_model(f'BoundDriver_{ref}', __base__=base, scope=scope,
        description=(str,Field(min_length=10,max_length=600,description=
            'Source-attributed cause or limitation. The selected scope supplies all reporting periods. '
            'Never add a year, date, implicit previous period or year-over-year comparison here. '
            'Describe seasonality qualitatively unless the same dated source sentence explicitly '
            'links a named activity to that half or quarter.')))


def scoped_copy_schema(base, ref, options, *, maximum=4):
    """Use per-owner Literal fields in both provider JSON schema and local validation."""
    if options is None:
        return base
    from .chart_decision_context import SourceDriver, _partition_driver_copy
    driver = scoped_driver_schema(SourceDriver, ref, options)
    annotation = Annotated[list[driver], BeforeValidator(_partition_driver_copy)]
    field = Field(default_factory=list,max_length=maximum) if maximum==4 else Field(min_length=1,max_length=maximum)
    return create_model(f'{base.__name__}_{ref}',__base__=base,drivers=(annotation,field))


_RELATIVE = re.compile(
    r'\b(?:yoy|qoq|mom|year[ -](?:on|over)[ -]year|quarter[ -](?:on|over)[ -]quarter|'
    r'month[ -](?:on|over)[ -]month|(?:a|one) year (?:earlier|ago)|'
    r'(?:prior|preceding|previous|last|corresponding|same) (?:fiscal )?'
    r'(?:year|quarter|month|half|period|interval|window)|(?:versus|compared (?:with|to)) '
    r'(?:the )?(?:prior|earlier|comparable) (?:year|period|quarter))\b|'
    r'同比|[环環]比|上年同期|去年同期|上一年度|去年|上季度', re.I)
_COORDINATE = re.compile(
    r'(?<!\d)(?:19|20)\d{2}(?!\d)|\b(?:FY|[1-9]\d?M|Q[1-4]|H[12])\s*\d{2,4}\b|'
    r'\b(?:months?|years?|quarter) ended\b|\b(?:third|fourth)[ -]half\b|'
    r'(?:上|前)一(?:年度|季度|期間|期间)', re.I)


def check_driver_period(driver, options, *, quotes=(), pages=None, explanation=None,
                        statement=None, coordinates=None, observations=None):
    """Check repaired and restored copies too, even when they bypass the author schema."""
    if driver.scope not in choices(options):
        raise ValueError(f'Unsupported scope {driver.scope!r}. Allowed driver periods: {options}.')
    if match := _COORDINATE.search(driver.description) or _RELATIVE.search(driver.description):
        raise ValueError(f'Unbound comparison reference {match[0]!r} in driver description. '
                         f'Use only the selected scope {driver.scope!r} for reporting periods.')
    match = OPERATING_WINDOW.search(driver.description)
    if statement is not None and (match or getattr(statement.relation, 'kind', None) == 'operating_cause'):
        from .operating_evidence import bind_operating_evidence
        try:
            return bind_operating_evidence(explanation, statement, coordinates, observations)
        except ValueError as exc:
            raise ValueError(f'Unbound timing in driver description for {statement.subject!r}, '
                             f'scope {driver.scope!r}, passages {driver.passages!r}: {exc}') from exc
    if match:
        if not bound_operating_window(driver.scope, driver.description, quotes, pages or {}):
            raise ValueError(f'Unbound timing {match[0]!r} in driver description. '
                             f'Scope {driver.scope!r}, passages {driver.passages!r}: '
                             'the same source sentence must bind the reporting endpoint, subject, '
                             'operating cause and time phrase. Do not introduce another comparison.')
    return explanation


def unbound_comparison(text):
    """Do not allow a new implicit comparison through date-free free text."""
    if match := _RELATIVE.search(text):
        return f'Unbound comparison reference {match[0]!r}. Bind the comparison in driver scope.'
    return ''
