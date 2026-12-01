"""Recover authored priority-patch copy against its original rejected review."""
import json
from itertools import permutations


def _legacy_calculation_order_matches(payload, result, expected):
    """Check old hashes that serialized additional scope blocks in Python set order."""
    from .retained_analysis import fingerprint
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog

    rows = {c['id']: c for c in payload['bound_calculations']}
    base = [cid for cid in calculation_catalog(result.observations) if cid in rows]
    remaining = rows.keys() - set(base)
    if not remaining:
        return False
    observations = {o.id: o for o in result.observations}
    groups = []
    for citation in payload['planned_source_citations']:
        ids = sorted(set(citation['observation_ids']))
        calculations = calculation_catalog([observations[oid] for oid in ids])
        group = tuple(cid for cid in calculations if cid in remaining)
        if group and group not in groups:
            groups.append(group)
            if len(groups) > 4:
                return False  # At most 24 exact historical arrangements on retry.
    for order in permutations(groups):
        ordered = dict.fromkeys([*base, *(cid for group in order for cid in group)])
        if ordered.keys() == rows.keys() and fingerprint({
                **payload, 'bound_calculations': [rows[cid] for cid in ordered]}) == expected:
            return True
    return False


def recover_checkpoint_patch(previous, context, rejected_issue, rejected):
    from .retained_analysis import SourceAuthoredAnalysisSelection, fingerprint
    from .retained_page_sources import AuthoredPageErrors, validate_authored_pages, writer_context
    from .retained_priority_patch import recover_priority_patch, merge_priority_patch
    from .retained_selection_coverage import _coverage_payload

    # The patch belongs to the immediately preceding rejected draft and its
    # independent priority review. Never pair it with an earlier run/attempt.
    warnings = previous.validation_warnings
    index = next(i for i, w in enumerate(warnings) if w is rejected_issue)
    if (not index or index + 1 >= len(warnings)
            or warnings[index - 1].code != 'retained_selection_coverage'
            or warnings[index + 1].code != 'retained_selection_format_repair'):
        return None
    review = json.loads(warnings[index - 1].message)
    repair = json.loads(warnings[index + 1].message)
    priorities = rejected.get('reviewed_priorities', [])
    if (not isinstance(repair, dict) or not isinstance(review, dict)
            or rejected.get('attempt') != 1 or repair.get('attempt') != 2 or repair.get('status') != 'failed'
            or not isinstance(repair.get('raw_response'), str) or not isinstance(repair.get('repair_response'), str)
            or not review.get('input_fingerprint') or review.get('copy_review_ids')
            or not priorities or not isinstance(review.get('review'), dict)):
        return None
    verdict = review.get('effective_review', review['review'])
    if (not isinstance(verdict, dict) or verdict.get('accepted') is not False
            or verdict.get('prioritized_insight_ids') != priorities):
        return None
    aliases = writer_context(context)[1]
    if rejected['row_ids'] != aliases:
        return None
    draft = rejected['rejected_draft']
    bound = SourceAuthoredAnalysisSelection.model_validate(draft)
    for decision in bound.decisions:
        if decision.page:
            decision.page.companion_ids = [aliases.get(k, k) for k in decision.page.companion_ids]
    failures, issues = [], {}
    try:
        validate_authored_pages(bound, context, previous)
    except AuthoredPageErrors as exc:
        failures.append(str(exc))
        issues.update(exc.by_insight)
    checked = dict(context, reviewed_priorities=[], earlier_review_questions={},
                   copy_validation_errors=failures, copy_review_ids=[])
    payload, _, _ = _coverage_payload(checked, bound, previous)
    expected = review['input_fingerprint']
    if fingerprint(payload) != expected and not _legacy_calculation_order_matches(payload, previous, expected):
        return None
    for item in verdict.get('page_issues', []):
        issues.setdefault(item['insight_id'], []).append(item['reason'])
    authored = recover_priority_patch(repair['raw_response'], repair['repair_response'], draft, priorities, issues)
    if authored is None:
        return None
    merged = merge_priority_patch(SourceAuthoredAnalysisSelection, draft, priorities, authored)
    return dict(source_sha256=previous.document.sha256, input_fingerprint=fingerprint(context),
                draft=merged.model_dump(mode='json', exclude_none=True))
