"""Rebind unapproved historical drafts for replanning. No review is inherited."""
import json
from pathlib import Path

from adaptive_document_agent.models.decision import DecisionDraft, DecisionReview
from adaptive_document_agent.services.decision_evidence import check_plan


def import_candidate(raw):
    if 'pages' in raw:
        return DecisionDraft.model_validate(raw)
    # Only the old wire format has fixed section names and inferred layouts.
    exhibits = [dict(x, layout='charts' if len(x['measures'])==2 else 'table') for x in raw['exhibits']]
    lead, risk, end = [dict(raw[key], layout='narrative') for key in ('opening','risks','decision')]
    return DecisionDraft(subject=raw['subject'], introduction_after=1,
                         pages=[lead,*exhibits,risk,end],coverage=raw['coverage'])


def read_candidate(path, result):
    path = Path(path)
    summary = json.loads((path.parent/'run_summary.json').read_bytes())
    if summary.get('original_sha256') != result.document.sha256:
        raise ValueError('Cannot use a decision draft from a different source PDF.')
    data = json.loads(path.read_bytes())
    if data.get('operation')!='DecisionDraft':
        raise ValueError('A DecisionDraft diagnostic or draft checkpoint is required.')
    if 'proposal' in data:
        if data.get('source_sha256') != result.document.sha256:
            raise ValueError('Saved draft identity differs from the current PDF.')
        return import_candidate(data['proposal'])
    payload, = [entry['response'] for entry in data['errors'] if entry.get('response')]
    return import_candidate(json.loads(payload))


def rejection_feedback(path, result):
    """Only reuse the critique paired with the single saved draft in this run."""
    path = Path(path)
    if list(path.parent.glob('*-DecisionDraft.json')) != [path]:
        return None
    reviews = [*path.parent.glob('*-DecisionReview.json'),*path.parent.glob('*-SemanticReview.json')]
    if len(reviews) != 1:
        return None
    record = json.loads(reviews[0].read_bytes())
    if record.get('operation') not in {'DecisionReview','SemanticReview'} or record.get('source_sha256') != result.document.sha256:
        raise ValueError('Prior review does not match the decision source.')
    review = DecisionReview.model_validate(record['proposal'])
    if not all((review.accepted, review.coverage_complete, review.evidence_supported, review.language_correct)):
        return review.assessment
    return None


def candidate_context(candidate, result, rows):
    """Carry the previous research forward as data, including the original observations."""
    refs = {p for page in candidate.narratives for point in page.points for p in point.context_pages}
    for exhibit in candidate.exhibits:
        refs.update(exhibit.context_pages)
        for measure in exhibit.measures:
            refs.update(rows[measure.series].pages)
    from adaptive_document_agent.services.decision_compiler import source_pages
    from adaptive_document_agent.services.decision_references import materialize, points
    rebound = candidate.model_copy(deep=True)
    from adaptive_document_agent.services.decision_review import check_links
    check_links(rebound,bind=True)
    templates = materialize(result, rebound, rows, source_pages(result), legacy=True)
    check_plan(result, rebound, rows, refs, templates={
        key:templates[id(point)] for key,point in points(rebound) if id(point) in templates})
    return sorted(refs)
