"""Remeasure a failed group compression without carrying over publication approval."""
from adaptive_document_agent.services.introduction_audience import audience_part_ids
from adaptive_document_agent.services.summary_validation import presentation_errors
from .summary_authored_coverage import authored_coverage_errors
from .summary_group_compression import _bindings
from .summary_layout_feedback import compression_binding_errors
from .summary_theme_layout import fit_paragraph_pair, pack_theme_pages


def pending_group_layout(review):
    if review.status != 'incomplete' or not review.plan_audits or not review.audience_part_ids:
        return False
    audit = review.plan_audits[-1]
    attempts = audit.get('layout_attempts', [])
    return (len(attempts) >= 2 and not audit.get('compact_semantic_review')
            and all(t.get('status') == 'overflow' and t.get('draft') for t in attempts[-2:])
            and bool(attempts[-2].get('group_compressions') or attempts[-2].get('single_group_compression'))
            and any(e.startswith('Summary layout repair exhausted: Body budget') for e in audit.get('errors', []))
            and bool(audience_part_ids(review)))


def reflow_group_draft(review, result, *, allow_pending_fit=False):
    """Keep each complete earlier group that fits, using only its own alternative otherwise."""
    from .compact_summary import SummarySynthesisDraft, compact_input, expand_compact

    audit = review.plan_audits[-1]
    before, after = audit['layout_attempts'][-2:]
    base = SummarySynthesisDraft.model_validate(before['draft'])
    alternative = SummarySynthesisDraft.model_validate(after['draft'])
    if (len(base.pages) != review.max_intro_slides or len(base.pages) != len(alternative.pages)
            or base.model_dump(exclude={'pages'}) != alternative.model_dump(exclude={'pages'})):
        return None
    edits = before.get('group_compressions') or [before['single_group_compression']]
    indices = {edit['index'] for edit in edits}
    if len(indices) != len(edits) or not indices <= set(range(len(base.pages))):
        return None
    probe = review.model_copy(deep=True)
    source, catalog = compact_input(probe)
    for index, (group, edited) in enumerate(zip(base.pages, alternative.pages, strict=True)):
        if (group.placement != 'body' or edited.placement != 'body' or group.title != edited.title
                or _bindings(group.items) != _bindings(edited.items)):
            return None
        if index not in indices:
            if group != edited:
                return None
            continue
        single = base.model_copy(update={'pages': [group]})
        if len(expand_compact(single, catalog, probe)) > 1:
            if not fit_paragraph_pair(group) or len(expand_compact(single, catalog, probe)) > 1:
                base.pages[index] = edited

    original = SummarySynthesisDraft.model_validate(audit['draft'])
    if compression_binding_errors(base, original, catalog) or authored_coverage_errors(base, source, catalog, {}):
        return None
    pages = pack_theme_pages(expand_compact(base, catalog, probe))
    if len(pages) > review.max_intro_slides:
        # This remains an unapproved input to paginate_draft. Retry only a
        # measured failure with the same evidence and no prior semantic verdict.
        return base if allow_pending_fit and pending_group_layout(review) else None
    if presentation_errors(probe, pages, result, verify_compact_review=False):
        return None
    return base
