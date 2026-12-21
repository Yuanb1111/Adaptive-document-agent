"""Carry a rejected edition's explicit review obligations across pagination and reload."""
from .decision_evidence import digest


def section_number(page, offsets):
    return page - sum(int(n) <= page for n in offsets)


def _locations(record):
    """Stable (section, point) coordinates survive continuation splits and merges."""
    offsets = record['continuation_offsets']
    for n, page in enumerate(record['draft']['pages'], 1):
        section = section_number(n, offsets)
        if page['layout'] == 'narrative':
            for j, point in enumerate(page['points'], 1):
                key = section, j + offsets.get(str(n), 0)
                yield key, f'{n}.{j}', (point['heading'], point['text'])
        else:
            yield (section, 0), str(n), (page['title'], page['takeaway'], page['implication'],
                                        page['measures'], page.get('reconciliation'))


def _chart_labels(record):
    for page in record['draft']['pages']:
        if page['layout'] in ('charts', 'chart_table'):
            measures = page['measures'] if page['layout'] == 'charts' else page['measures'][:1]
            for measure in measures:
                yield str(measure['series']), measure['label']


def revision_scope(previous, current, review, patch, rows):
    """Carry all prior checks forward. An edit needs a real visible change on a cited page."""
    before = {key: (int(loc.split('.')[0]), value) for key, loc, value in _locations(previous)}
    changed = {key: before.get(key, (None,))[0] for key, _, value in _locations(current)
               if key not in before or before[key][1] != value}
    # An appended point belongs to the last physical page of its original section.
    for key, page in changed.items():
        if page is None:
            changed[key] = max(n for (section, _), (n, _) in before.items() if section == key[0])
    obligations = list(previous.get('review_scope', {}).get('repairs', []))
    for i, finding in enumerate(review.findings, 1):
        if finding.severity not in ('major', 'minor'):
            continue
        targets = [list(k) for k, page in changed.items() if page in finding.authored_pages]
        if not targets:
            raise ValueError(f'Finding {i} lacks a visible revision at its cited location.')
        obligations.append(dict(finding=i, verdict=patch.verdict, targets=targets,
                                sources=finding.physical_sources, correction=finding.correction,
                                severity=finding.severity))
    scope = dict(version=1, parent=patch.parent, agenda=digest(current['focus']), repairs=obligations)
    # Preserve an explicit correction to the exact original chart label. Short
    # captions and translations remain the author's choice for other rows.
    original = set(_chart_labels(previous))
    labels = dict(previous.get('review_scope', {}).get('restored_labels', {}))
    for series, label in _chart_labels(current):
        if (series, label) not in original and label == rows[int(series)].source_label:
            labels[series] = label
    if labels:
        scope['restored_labels'] = labels
    return scope


def review_checklist(record):
    """Return a closed list of commitments, never an approval inferred from citation overlap."""
    scope = record['review_scope']
    if (scope.get('version') != 1 or scope.get('agenda') != digest(record['focus'])
            or not scope.get('repairs') or not scope.get('parent')):
        raise ValueError('Missing or changed revision scope.')
    locations = {key: loc for key, loc, _ in _locations(record)}
    labels = scope.get('restored_labels', {})
    displayed = list(_chart_labels(record))
    if (not labels.keys() <= {key for key, _ in displayed}
            or any(key in labels and label != labels[key] for key, label in displayed)):
        raise ValueError('A restored source chart label changed during revision.')
    checks = {f'D{i}': dict(disclosure=i) for i in range(1, len(record['disclosure_locations']) + 1)}
    for i, item in enumerate(scope['repairs'], 1):
        targets = [locations.get(tuple(key)) for key in item['targets']]
        if (not targets or None in targets or not item['sources']
                or not set(item['sources']) <= set(record['pages'])):
            raise ValueError('Unverified repair target or physical source.')
        checks[f'R{i}'] = dict(authored_locations=targets, physical_sources=item['sources'],
                               correction=item['correction'])
    return checks


def require_checks(record, review):
    if 'review_scope' not in record:
        return
    expected = review_checklist(record)
    if review is None:
        return
    checks = getattr(review, 'checks', [])
    if len(checks) != len(expected) or {c.id for c in checks} != expected.keys():
        raise ValueError('Independent review must check every disclosure and repair exactly once.')
    unresolved = [c.id for c in checks if not c.verified]
    if unresolved:
        raise ValueError('Unresolved independent review checks: ' + ', '.join(unresolved))
