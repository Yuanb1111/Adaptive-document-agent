"""Compile comparable source rows; only the model chooses which ones matter."""
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

from adaptive_document_agent.models.decision import DecisionDraft, DecisionPage
from .decision_quantities import quantity_sources
from .decision_units import cell_digits, display_unit
from .slide_budgets import resolved_limits


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def source_amount(raw):
    literal = raw.strip().replace(',', '').replace('−', '-').replace('%', '').strip()
    if literal.startswith('(') and literal.endswith(')'):
        literal = '-' + literal[1:-1]
    try:
        value = Decimal(literal)
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


@dataclass(frozen=True)
class Series:
    key: int
    observations: tuple
    table: object | None = field(default=None,repr=False,compare=False)
    singletons: tuple = field(default=(),repr=False,compare=False)

    @property
    def source_label(self):
        first = self.observations[0]
        return self.table.rows[first.row_id].cells[0] if self.table else first.metric_original

    @property
    def periods(self):
        return tuple(o.period for o in self.observations)

    @property
    def pages(self):
        return sorted({e.page for o in self.observations for e in o.evidence if e.table_id == o.table_id})

    @property
    def values(self):
        return tuple(source_amount(o.raw_value) for o in self.observations)

    @property
    def change(self):
        # Absolute changes remain meaningful across zero. Use pp for rates.
        value = self.values[-1] - self.values[-2]
        return f'{value:+,f}' + (' pp' if self.observations[0].unit == 'percent' else '')

    @property
    def unit(self):
        return display_unit(self.observations[0])

    def record(self):
        first = self.observations[0]
        return dict(id=self.key, measure=first.metric_original, section=first.parent_section,
                    context=first.dimensions.get('table_context'), entity=first.entity,
                    pages=self.pages, periods=self.periods, unit=self.unit,
                    column=next(e.column_label for e in first.evidence if e.row_label and e.text == first.raw_value),
                    values=[o.raw_value for o in self.observations],
                    assurance=[o.audited_status for o in self.observations],
                    latest_change=self.change)


def _verified_count(o, table):
    """Honor an explicit count classification when the table has no unit caption."""
    j = o.column_id
    types = getattr(table,'column_types',())
    return (o.unit=='count' and o.unit_scale==1 and not o.currency and o.display_unit
            and o.semantic_type=='count' and o.unit_family=='count'
            and j and 0<j<len(types) and types[j]=='count'
            and o.dimensions.get('column_role')=='count'
            and j<len(table.headers) and table.headers[j]==o.metric_original
            and re.fullmatch(r'\d+(?:,\d{3})*',o.raw_value))


def _cell_matches(o, table, *, quotation=False):
    if (not table or o.validation_status != 'valid' or o.value is None
            or not (o.raw_unit or _verified_count(o,table)
                    or (quotation and o.unit in ('percent', 'days', 'multiple') and o.display_unit))
            or o.unit not in ('currency', 'percent', 'days', 'multiple', 'count', 'volume')
            or not o.period or not o.unit_scale or o.unit_scale <= 0
            or o.row_id is None or not 0 <= o.row_id < len(table.rows)
            or not o.column_id or o.column_id < 1 or (o.unit == 'currency' and not o.currency)):
        return False
    row = table.rows[o.row_id]
    j = o.column_id
    number = source_amount(cell_digits(o) if quotation and o.unit != 'currency' else o.raw_value)
    if (number is None or number * Decimal(str(o.unit_scale)) != Decimal(str(o.value))
            or row.alignment_status != 'resolved' or j >= min(len(row.cells), len(table.column_periods), len(table.headers))
            or row.cells[j] != o.raw_value or table.column_periods[j] != o.period
            or not any(e.table_id == o.table_id and e.page == row.page and e.text == o.raw_value
                       and e.row_label and e.row_label == row.cells[0] and e.column_label == table.headers[j]
                       for e in o.evidence)):
        return False
    return True


def catalogue(result):
    tables = {t.table_id:t for p in result.document.pages for t in p.tables}
    groups = defaultdict(list)
    for o in result.observations:
        if not _cell_matches(o, tables.get(o.table_id)):
            continue
        # Never connect stock dates to flow periods, or full years to interims.
        period = re.fullmatch(r'(FY|[1-9]\d?M|Q[1-4]|H[12])?((?:19|20)\d\d)', o.period)
        if period:
            basis = period[1] or 'year'
        elif o.as_of_date == o.period and re.fullmatch(r'\d{4}-\d\d-\d\d', o.period):
            basis = 'date'
        else:
            continue
        key = (o.table_id, o.row_id, o.entity, o.metric_original, o.raw_unit, o.currency, o.unit,
               o.display_unit if not o.raw_unit else None,
               o.unit_scale, o.period_type, o.period_basis, basis, o.dimensions.get('column_role'),
               tuple(sorted(o.category_dimensions.items())))
        groups[key].append(o)
    # Preserve catalogue numbering and digests. One observation is never a trend.
    singles = defaultdict(list)
    for group in groups.values():
        if len(group)==1 and group[0].unit=='currency':
            singles[group[0].table_id].append(group[0])
    singletons = {key:tuple(values) for key,values in singles.items()}
    output = {}
    # New kinds of evidence must never renumber historical chart sources.
    for rows in sorted(groups.values(),key=lambda group:not group[0].raw_unit):
        if len({o.period for o in rows}) != len(rows) or len(rows) < 2:
            continue
        rows.sort(key=lambda o:o.period)
        key = len(output) + 1
        table_id = rows[0].table_id
        output[key] = Series(key, tuple(rows[-5:]),tables[table_id],singletons.get(table_id,()))
    return output


def limits_with_introduction(result, intro):
    requirements = result.profile.report_requirements
    total = min([20, *resolved_limits(requirements)])
    remaining = total - 2 - intro
    ceiling = min([remaining, *resolved_limits(requirements, section='analysis')])
    return dict(total=total,authorable_pages=remaining,reserved_introduction=intro,
                maximum_exhibits=ceiling)


def budget_for(result):
    """Reserve the native introduction, cover and closing before allocating reader pages."""
    from .summary_pagination import introduction_pages
    return limits_with_introduction(result,len(introduction_pages(result)))


def page_budget(result):
    budget = budget_for(result)
    return budget['authorable_pages'],budget['maximum_exhibits']


def capacity(result):
    return page_budget(result)[1]


def quoted_figures(result, cited):
    """Use original, validated cells, including singletons outside the comparison catalogue."""
    from .decision_totals import verified_totals
    tables = {t.table_id:t for p in result.document.pages for t in p.tables}
    valid = []
    for o in result.observations:
        if o.unit not in ('currency','percent','days','multiple'):
            continue
        table = tables.get(o.table_id)
        if _cell_matches(o, table, quotation=True):
            valid.append((o, table))
    support = defaultdict(list)
    money = [(o,t) for o,t in valid if o.unit == 'currency']
    for o, _, evidence in verified_totals(tables, money, cited, source_amount):
        support[o.id].append(evidence)
    index = defaultdict(list)
    for o, table in valid:
        if table.rows[o.row_id].page in cited or o.id in support:
            index[cell_digits(o)].append((o, table, support.get(o.id, [])))
    return index


def check_plan(result, draft, inventory, focus_pages, *, templates=None, strict_ids=False):
    from .decision_references import expand, reference_book
    from .decision_review import check_links, matrix_groups
    remaining, ceiling = page_budget(result)
    if len(draft.pages) > remaining or len(draft.exhibits) > ceiling:
        raise ValueError('Reader pages exceed the available physical budget.')
    if draft.introduction_after > len(draft.pages):
        raise ValueError('Introduction position falls outside the plan.')
    texts = {p.page_number:' '.join(p.text.split()) for p in result.document.pages}
    if not set(focus_pages) <= texts.keys():
        raise ValueError('The publication refers to a missing PDF page.')
    seen = set()
    for n, exhibit in enumerate(draft.exhibits, 1):
        rows = [m.series for m in exhibit.measures]
        if not set(rows) <= inventory.keys() or len(set(rows)) != len(rows):
            raise ValueError(f'Unknown or duplicate source series in exhibit {n}: {rows}')
        if exhibit.layout=='statement':
            from .decision_statements import statement
            statement(exhibit,inventory)
        elif exhibit.layout in ('balances','annual_and_balances'):
            from .decision_balances import split_rows
            split_rows(exhibit,inventory)
        elif len({inventory[k].periods for k in rows}) != 1:
            raise ValueError(f'Exhibit {n} mixes different reporting windows: {rows}')
        if exhibit.layout=='paired_table' and len(inventory[rows[0]].periods)!=2:
            raise ValueError('An extended comparison requires exactly two matched periods.')
        if exhibit.layout=='matrix':
            matrix_groups(exhibit, inventory)
        if frozenset(rows) in seen:
            raise ValueError(f'Duplicated comparison in exhibit {n}')
        seen.add(frozenset(rows))
        if not set(exhibit.context_pages) <= set(focus_pages):
            raise ValueError(f'Exhibit {n} cites unread context.')
        if len({m.label.casefold() for m in exhibit.measures}) != len(rows):
            raise ValueError(f'Exhibit {n} needs distinguishable measure labels.')
    check_links(draft)
    originals = {p.page_number:p for p in result.document.pages if p.page_number in focus_pages}
    cited = {n for page in draft.narratives for point in page.points for n in point.context_pages}
    observations = quoted_figures(result, cited)
    unused = dict(templates or {})
    book = reference_book(observations, {n:texts[n] for n in cited}, calendar_refs=True) if unused else {}
    bindings = {}
    for i, page in enumerate(draft.pages, 1):
        if not isinstance(page, DecisionPage):
            continue
        for j, point in enumerate(page.points, 1):
            if (point.exhibit is not None and point.exhibit > len(draft.exhibits)
                    or not point.exhibit and not point.context_pages
                    or not set(point.context_pages) <= set(focus_pages)):
                raise ValueError(f'Unbound decision point: {point.heading}')
            key = f'{i}.{j}'
            template = unused.pop(key, point.text)
            display, residual, proofs = expand(template, point.context_pages, book, strict=strict_ids)
            if display != point.text:
                raise ValueError(f'Displayed text differs from the cited evidence at {key}.')
            quoted = {cell['page'] for cell in proofs}
            quoted |= quantity_sources(residual, point.context_pages, texts, observations=observations,
                                      originals=originals, proofs=proofs)
            if proofs:
                bindings[key] = dict(pages=sorted(quoted), cells=proofs)
    if unused:
        raise ValueError('Unmatched decision point reference.')
    if not any(len(x.chart_measures) >= 2 for x in draft.exhibits):
        raise ValueError('Include a native multi-chart comparison in the decision edition.')
    if any(re.search(r'\d', text) for text in authored_copy(draft, include_details=False)):
        raise ValueError('Use bound numbers in charts and tables only. Numerical prose requires an evidence binding.')
    return bindings


def authored_copy(draft, *, include_details=True):
    yield draft.subject
    for section in draft.narratives:
        yield section.title
        yield section.takeaway
        for point in section.points:
            yield point.heading
            if include_details:
                yield point.text
    for exhibit in draft.exhibits:
        yield exhibit.title
        yield exhibit.takeaway
        yield exhibit.implication
        for measure in exhibit.measures:
            yield measure.label
        if exhibit.reconciliation:
            for extra in exhibit.reconciliation.additional:
                yield extra.label


def fingerprint(result, draft, inventory, pages, review, continuations=None, preflight=None, bindings=None,
                passages=None, review_scope=None):
    from .presentation_language import resolve_language
    from .compact_evidence import archive
    from .decision_statements import statement_evidence
    from .decision_assurance import reviewed_headers
    statements = statement_evidence(draft,inventory)
    headers = reviewed_headers(result,draft,inventory) if review is not None else {}
    return digest(dict(document=result.document.sha256, language=resolve_language(result.profile).language,
        **({'review_scope':review_scope} if review_scope is not None else {}),
        **({'reviewed_date_headers':headers} if headers else {}),
        **({'statements':statements} if statements else {}),
        **({'continuation_offsets':continuations} if continuations else {}),
        **({'preflight':preflight} if preflight else {}),
        **({'numeric_bindings':bindings} if bindings else {}),
        **({'qualitative_bindings':passages} if passages else {}),
        plan=draft.model_dump(), review=review.model_dump() if review else None, archive=archive(result),
        observations=[[o.model_dump(mode='json') for o in inventory[m.series].observations]
                      for x in draft.exhibits for m in x.measures],
        pages={p.page_number:p.text for p in result.document.pages if p.page_number in pages},
        context=sorted(pages), intro=[p.model_dump(mode='json') for p in result.presentation_plan.company.summary_pages]))


def require_review(draft, review, *, pages=None):
    from .decision_review import validate_findings
    validate_findings(draft,review,pages)
    if (not all([review.accepted, review.language_correct, review.evidence_supported, review.coverage_complete])
            or sorted(review.supported_exhibits) != list(range(1, len(draft.exhibits)+1))):
        raise ValueError('Decision review rejected the publication. ' + review.assessment)


def validate_record(result, record, review):
    draft = DecisionDraft.model_validate(record['draft'])
    inventory = catalogue(result)
    pages = record['pages']
    bindings = check_plan(result, draft, inventory, pages, templates=record.get('templates'),
                          strict_ids=record.get('strict_ids', False))
    if any(cell['page'] not in pages for binding in bindings.values() for cell in binding['cells']):
        raise ValueError('A corroborating PDF page is missing from the review.')
    if bindings != record.get('numeric_bindings', {}):
        raise ValueError('The reviewed numeric source cells changed.')
    if review is not None:
        require_review(draft, review, pages=pages)
        from .decision_assurance import check_dated_copy
        check_dated_copy(draft,inventory,bindings)
    preflight = None
    passages = {}
    if 'coverage_locations' in record or 'priorities' in record.get('focus', {}):
        from adaptive_document_agent.models.decision import read_focus
        from .decision_coverage import coverage_locations, disclosure_locations
        focus = read_focus(record['focus'])
        from .decision_passages import bind_passages
        passages = bind_passages(result,focus,draft,record.get('templates'))
        preflight = focus.model_dump()
        sources = {p.page_number:' '.join(p.text.split()) for p in result.document.pages if p.page_number in pages}
        if not set(focus.pages) <= sources.keys() or (
                coverage_locations(focus, draft, inventory, sources, bindings) != record.get('coverage_locations')):
            raise ValueError('The reviewed material disclosure locations changed.')
        if disclosure_locations(focus,draft,bindings,passages,rows=inventory,pages=pages) != record.get('disclosure_locations',[]):
            raise ValueError('The evidence for a required disclosure changed.')
        if getattr(focus,'topics',None):
            from .decision_review import audit_plan
            from adaptive_document_agent.models.decision import SemanticReview
            if review is not None and not isinstance(review,SemanticReview):
                raise ValueError('A materiality agenda requires a graded independent review.')
            if record.get('audit') != audit_plan(result,draft,focus,record,inventory):
                raise ValueError('Stale page counts, links or topic coverage.')
    if passages!=record.get('qualitative_bindings',{}) or (
            not passages and any(p.passages for page in draft.narratives for p in page.points)):
        raise ValueError('The reviewed source paragraphs changed.')
    from .decision_scope import require_checks
    require_checks(record, review)
    if fingerprint(result, draft, inventory, pages, review, record.get('continuation_offsets'), preflight,
                   bindings, passages, record.get('review_scope')) != record['fingerprint']:
        raise ValueError('The decision review is stale. Recheck the source, decisions and exhibits.')
    return draft, inventory


def checked_edition(result):
    from .decision_compiler import preview_active
    record = result.decision_edition
    if record.get('review') is None:
        if not preview_active(record):
            raise ValueError('An unreviewed draft cannot be published.')
        return validate_record(result, record, None)
    from adaptive_document_agent.models.decision import read_review
    return validate_record(result, record, read_review(record['review']))
