"""Structural decisions belong to Python. Reviewers judge meaning and materiality."""
from collections import defaultdict

from adaptive_document_agent.models.decision import Exhibit, SemanticReview
from .decision_references import points


def matrix_groups(exhibit, rows):
    """Group comparable measures by the original source row and repeated columns."""
    groups, sources, types = {}, {}, {}
    for measure in exhibit.measures:
        parts = [v.strip() for v in measure.label.split('|')]
        if len(parts)!=2 or not all(parts):
            raise ValueError('Matrix labels must be category | measure.')
        label, metric = parts
        row = rows[measure.series]
        if len(row.periods) not in (2,3) or row.periods != rows[exhibit.measures[0].series].periods:
            raise ValueError('Matrix columns require two or three matched periods.')
        data = groups.setdefault(label,{})
        names = {e.row_label for o in row.observations for e in o.evidence
                 if e.table_id==o.table_id and e.text==o.raw_value and e.row_label}
        if len(names)!=1 or sources.setdefault(label,next(iter(names)))!=next(iter(names)):
            raise ValueError('Matrix mixes source categories.')
        identity = (row.unit,row.record()['column'],row.observations[0].unit)
        if metric in data or types.setdefault(metric,identity)!=identity:
            raise ValueError('Matrix columns have incompatible source units or metrics.')
        data[metric] = row
    keys = list(types)
    if (not 2<=len(keys)<=3 or len(keys)*len(row.periods)>6
            or not 2<=len(groups)<=4 or len(set(sources.values()))!=len(groups)
            or any(list(values)!=keys for values in groups.values())):
        raise ValueError('A matrix requires complete categories in the same measure order.')
    return groups


def check_links(draft, *, bind=False, strict=False):
    members = [{m.series for m in e.measures} for e in draft.exhibits]
    for key,point in points(draft):
        support = set(point.supporting_series)
        if not support:
            if strict and point.exhibit is not None:
                raise ValueError(f'Missing series for exhibit link at {key}.')
            continue
        choices = [i for i,group in enumerate(members,1) if support<=group]
        if len(support)!=len(point.supporting_series) or not choices:
            raise ValueError(f'No single exhibit supports the declared series at {key}.')
        # The complete list of selected series uniquely locates a panel even
        # after a numeric slide has been inserted. Never rewrite saved links.
        if bind and len(choices)==1 and (point.exhibit is None or
                (strict and point.exhibit <= len(members) and len(support) > 1)):
            point.exhibit = choices[0]
        if point.exhibit not in choices:
            raise ValueError(f'Incorrect or ambiguous exhibit link at {key}.')


def audit_plan(result, draft, focus, record, rows):
    """Map authored positions, PDF pages and native measures without semantic inference."""
    from .decision_evidence import budget_for
    check_links(draft,strict=True)
    budget = budget_for(result)
    available,ceiling = budget['authorable_pages'],budget['maximum_exhibits']
    intro = budget['reserved_introduction']
    total = len(draft.pages)+intro+2
    if (len(draft.pages)>available or len(draft.exhibits)>ceiling
            or total>min(20,record['total_limit']) or total>available+intro+2):
        raise ValueError('Physical or authored slide budget exceeded.')
    counts = dict(authored=len(draft.pages),authored_limit=available,introduction=intro,
                  exhibits=len(draft.exhibits),cover=1,closing=1,total=total,limit=available+intro+2)
    index, citations,links = {},defaultdict(set),{}
    for pos,page in enumerate(draft.pages,1):
        physical = pos+1+(intro if pos>draft.introduction_after else 0)
        if isinstance(page,Exhibit):
            ids = [m.series for m in page.measures]
            cited = set(page.context_pages)|{p for k in ids for p in rows[k].pages}
            index[str(len(index)+1)] = dict(authored=pos,slide=physical,series=ids,
                                           pdf=sorted(cited),title=page.title)
            for n in cited:
                citations[n].add(pos)
    for key,point in points(draft):
        pos = int(key.split('.')[0])
        cited = set(point.context_pages)
        cited.update(c['page'] for c in record['numeric_bindings'].get(key,{}).get('cells',[]))
        for n in cited:
            citations[n].add(pos)
        links[key] = dict(pdf=sorted(cited),series=point.supporting_series,exhibit=point.exhibit)
    topics = []
    for topic in focus.topics:
        visible = set()
        for number in topic.disclosures:
            loc = record['disclosure_locations'][number-1]
            visible.update(n for entries in loc['exhibits'].values() for n in entries)
            visible.update(int(k.split('.')[0]) for entries in loc['points'].values() for k in entries)
        cited = {n for p in topic.source_pages for n in citations[p]}
        if not set(topic.source_pages)<=set(record['pages']):
            raise ValueError(f'Unverified topic sources for {topic.topic}.')
        if topic.level=='P0' and (not (visible or cited) or
                                 any(not citations[n] for n in topic.source_pages)):
            raise ValueError(f'Missing required evidence or explicit limitation for {topic.topic}.')
        topics.append(dict(topic=topic.topic,level=topic.level,authored=sorted(visible|cited),
                           rationale=topic.rationale))
    from .decision_statements import statement_evidence
    statements = statement_evidence(draft,rows)
    return dict(counts=counts,exhibits=index,points=links,topics=topics,
                **({'statements':statements} if statements else {}))


def validate_findings(draft, review, pages=None):
    if not isinstance(review,SemanticReview):
        return
    blockers = []
    for finding in review.findings:
        if any(n>len(draft.pages) for n in finding.authored_pages):
            raise ValueError('Review refers to an unknown authored position.')
        if pages is not None and not set(finding.physical_sources)<=set(pages):
            raise ValueError('Review cites an unread source.')
        if finding.severity in ('major','critical'):
            if not finding.physical_sources or not finding.authored_pages:
                raise ValueError('Blocking findings must identify the location and supporting source.')
            blockers.append(finding.problem)
    if blockers:
        raise ValueError('Decision review rejected the publication. '+' '.join(blockers))
