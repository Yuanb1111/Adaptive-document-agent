"""Retrieval and structural checks. Materiality and meaning belong to the reviewers."""
from collections import defaultdict
import re
from pathlib import Path

from adaptive_document_agent.models.decision import Disclosure, QualitativeDisclosure, Exhibit
from .decision_evidence import quantity_sources
from .decision_literals import prose_spans
from .decision_references import points


def evidence_directory(pages, rows):
    """Compact, bounded numeric context near search hits. Hits carry no materiality verdict."""
    from .decision_balances import balance_windows
    index = page_directory(pages)
    index['balance_windows'] = balance_windows(rows)
    series = []
    for key, row in rows.items():
        rec = row.record()
        first = row.observations[0]
        series.append([key,rec['measure'],first.category_dimensions,rec['column'],
                       rec['unit'],rec['periods'],rec['pages'],row.source_label])
    terms = index['occurrences_by_page']
    # Interleave terms so a frequent phrase cannot consume the entire excerpt budget.
    groups = []
    for term, hits in terms.items():
        ranked = sorted(hits, key=lambda item:(-item[1], item[0]))
        groups.append([(term,n) for n,_ in ranked[:4]])
    seen = defaultdict(list)
    excerpts = []
    for rank in range(4):
        for group in groups:
            if len(group)<=rank or len(excerpts)>=120:
                continue
            term,n = group[rank]
            text = pages[n]
            match = re.search(re.escape(term),text,re.I)
            if not match or any(a<=match.start()<b for a,b in seen[n]):
                continue
            a,b = max(0,match.start()-70),match.end()+230
            spans = {key:cell['display'] for key,cell in prose_spans(n,text) if a<=cell['start'] and cell['end']<=b}
            if spans or re.search(r'\d', text[a:b]):
                excerpts.append([n,text[a:b],spans])
                seen[n].append((a,b))
    index.update(series_columns=['id','measure','category','column','unit','periods','pages','original row label'],
                 series=series, excerpts=excerpts)
    return index


def _balance_identity(row):
    """Identity of a repeated dated row, including the exact signed source cells."""
    from .decision_balances import dated_pair
    from .decision_assurance import column_status
    if not dated_pair(row) or not row.source_label.strip():
        return None
    return (row.source_label, row.unit, tuple(
        (o.metric_original, o.entity, o.category_dimensions, o.dimensions.get('column_role'),
         o.currency, o.unit, o.unit_scale, o.period, o.period_type, o.period_basis,
         o.as_of_date, o.raw_value, o.value, column_status(row,i))
        for i,o in enumerate(row.observations)))


def _repeated_balances(target, series, rows, pages):
    if not rows:
        return {}
    repeats = {}
    for k in target.series:
        if k in series or k not in rows or not set(rows[k].pages) <= set(pages):
            continue
        label = rows[k].source_label
        signature = _balance_identity(rows[k])
        if signature is None:
            continue
        matches = [s for s in series if rows[s].source_label == label
                   and rows[s].pages != rows[k].pages and _balance_identity(rows[s]) == signature]
        if len(matches) == 1:
            visible, = matches
            repeats[str(k)] = dict(visible_series=visible, source_pages=rows[k].pages,
                                   visible_pages=rows[visible].pages,
                                   observations=[o.id for o in rows[k].observations])
    return repeats


def disclosure_locations(focus, draft, bindings, passages=None, *, rows=None, pages=()):
    """Only on-slide measures or independently expanded point witnesses count."""
    series, refs = defaultdict(list), defaultdict(list)
    for index, page in enumerate(draft.pages, 1):
        if isinstance(page, Exhibit):
            for m in page.measures:
                series[m.series].append(index)
    for key,_ in points(draft):
        for cell in bindings.get(key,{}).get('cells',()):
            for ref in {cell.get('observation'),cell.get('reference')} - {None}:
                if key not in refs[ref]:
                    refs[ref].append(key)
    result = []
    for number,target in enumerate(getattr(focus,'disclosures',()),1):
        if isinstance(target,QualitativeDisclosure):
            matched = defaultdict(list)
            for key,items in (passages or {}).items():
                for item in items:
                    if item['disclosure']==number:
                        matched[item['passage']].append(key)
            if not matched:
                raise ValueError(f'Missing visible paragraph evidence for {target.topic!r}.')
            result.append(dict(topic=target.topic,kind='qualitative',exhibits={},points=dict(matched)))
            continue
        repeats = _repeated_balances(target,series,rows,pages)
        missing = [k for k in target.series if k not in series and str(k) not in repeats] + [
            k for k in target.references if k not in refs]
        if missing:
            raise ValueError(f'Missing visible evidence for {target.topic!r}: {missing}')
        locations = {str(k):series[k if k in series else repeats[str(k)]['visible_series']] for k in target.series}
        result.append(dict(topic=target.topic, exhibits=locations,
                           points={k:refs[k] for k in target.references},
                           **({'repeated_balances':repeats} if repeats else {})))
    return result


def page_directory(pages):
    """Index occurrences anywhere on each page, including outside the opening excerpt."""
    path = Path(__file__).resolve().parents[1] / 'prompts' / 'decision_search_terms.txt'
    terms = path.read_text(encoding='utf-8').splitlines()
    index = defaultdict(list)
    openings = []
    for number, text in sorted(pages.items()):
        openings.append([number, text[:104]])
        folded = text.casefold()
        for term in terms:
            if term and (count := folded.count(term.casefold())):
                index[term].append((number, count))
    return dict(physical_page_openings=openings, occurrences_by_page=dict(index))


def coverage_locations(focus, draft, rows, pages, bindings=None):
    """Locate visible support in final authored order. Metadata and notes cannot count."""
    matches = [set() for _ in focus.priorities]
    targets = getattr(focus, 'disclosures', ())
    required = {ref for topic in targets if isinstance(topic,Disclosure) for ref in topic.references}

    def bind(index, citations, quoted):
        for locations, issue in zip(matches, focus.priorities, strict=True):
            if set(issue.pages).intersection(quoted if issue.quote_values else citations):
                locations.add(index)

    for index, page in enumerate(draft.pages, 1):
        if isinstance(page, Exhibit):
            sources = {n for m in page.measures for n in rows[m.series].pages}
            bind(index, sources.union(page.context_pages), set())
        else:
            for j, point in enumerate(page.points, 1):
                bound = (bindings or {}).get(f'{index}.{j}')
                if targets:
                    quoted = {c['page'] for c in (bound or {}).get('cells',())
                              if c.get('reference') in required or c.get('observation') in required}
                else:
                    quoted = bound['pages'] if bound else quantity_sources(point.text, point.context_pages, pages)
                bind(index, point.context_pages, quoted)
    result = []
    for issue, locations in zip(focus.priorities, matches, strict=True):
        if not locations:
            kind = 'source quantity in visible text' if issue.quote_values else 'visible citation'
            raise ValueError(f'Missing {kind} for preflight priority {issue.question!r} (PDF {issue.pages}).')
        result.append(sorted(locations))
    return result
