"""Relate a prior review to the current displayed finding without reusing approval."""
import json
from .retained_analysis import fingerprint


def displayed_findings(slides):
    return {s['id']:dict(insight_ids=s['insight_ids'], wording=fingerprint(
        [s['title'],s['message'],s['bullets']])) for s in slides}


def previous_page_assessments(result, previous, current, *, code):
    latest = next((w for w in reversed(result.validation_warnings) if w.code == code), None)
    if latest is None:
        return [], []
    try:
        record = json.loads(latest.message)
        if (record.get('document_sha256') != result.document.sha256
                or type(previous).model_validate(record.get('effective_review',record['review'])) != previous):
            return [], []
        prior = record['displayed_findings']
    except (ValueError, TypeError, KeyError):
        return [], []
    questions, unchanged = [], []
    for verdict in previous.verdicts:
        old = prior.get(verdict.slide_id)
        if not old or not old.get('insight_ids'):
            continue
        matches = [(sid,row) for sid,row in current.items() if row['insight_ids'] == old['insight_ids']]
        if len(matches) != 1:
            continue
        sid, row = matches[0]
        if not verdict.accepted:
            questions.append(dict(slide_id=sid, question=verdict.reason))
        elif row['wording'] == old['wording']:
            unchanged.append(dict(slide_id=sid, prior_assessment=verdict.reason))
    return questions, unchanged
