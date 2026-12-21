"""Bind unqualified claims to displays and explicit claims to bound periods."""
import re


def _displayed_ids(slide, charts):
    chart_ids = [*slide.chart_ids, *(cid for block in slide.visual_blocks for cid in block.chart_ids)]
    return {oid for cid in chart_ids if cid in charts for oid in charts[cid].observation_ids} | {
        oid for block in slide.visual_blocks if block.role in {"table", "kpi"}
        for oid in block.observation_ids}


def _on_displayed_series(observations, displayed, *, copy_text=''):
    """Keep unrelated metrics testable; only scope a represented metric's series."""
    from adaptive_document_agent.document_model import period_sort_key
    from adaptive_document_agent.document_model.series import source_context_key

    def key(item):
        dimensions = {**item.dimensions, **item.category_dimensions}
        return ((item.metric_canonical or item.metric_original).strip().casefold(),
                item.entity, item.unit, item.unit_scale, item.currency, item.ifrs_status,
                item.effective_table_id, source_context_key(item),
                tuple(sorted({e.row_label for e in item.evidence if e.row_label})),
                tuple(sorted((key, str(value)) for key, value in dimensions.items()
                             if key not in {"table_context", "section", "column_role", "period_basis"})))
    # Explicit existing endpoints extend the represented ranges, preserving
    # compatible intermediate observations needed to detect hidden reversals.
    displayed = set(displayed) | {item.id for item in observations if item.period and
        re.search(r'(?<!\w)' + re.escape(item.period) + r'(?!\w)', copy_text, re.I)}
    shown = {}
    for item in observations:
        if item.id in displayed:
            shown.setdefault(key(item), []).append(item)

    def keep(item):
        peers = shown.get(key(item), [])
        periods = {peer.period for peer in peers if peer.period}
        if len(periods) < 2 or item.id in displayed or item.period in periods:
            return True
        # Intermediate observations remain necessary to check reversals. Only
        # outside periods of the identical source row can be coverage-only.
        comparable = [peer for peer in peers if (peer.period_type, peer.period_basis)
                      == (item.period_type, item.period_basis) and peer.period]
        return bool(item.period and comparable and min(period_sort_key(peer.period) for peer in comparable)
                    <= period_sort_key(item.period) <= max(period_sort_key(peer.period) for peer in comparable))
    return [item for item in observations if keep(item)]


def _message_scope(slide, text, context, ids=None):
    """A reused sentence with different row bindings is a separate claim."""
    if text != slide.message or ids is not None and ids != set(slide.observation_ids):
        return {}
    bound = (context or {}).get(slide.id)
    judgment = getattr(bound, 'judgment', None) if getattr(bound, 'message', None) == text else None
    return {"judgment": judgment} if judgment else {}


def validate_displayed_claims(validator, slide, observations, plan, charts, *, result=None,
                              checked_context=None, changed_caption=None):
    """Read-only component views; raw references and independent bullets survive.

    A summary copy of a detailed claim follows that page's visible comparison.
    A distinct, explicitly bound summary statement retains its own period scope.
    """
    from .flow_date_notation import normalize_bound_comparisons
    displayed = _displayed_ids(slide, charts) if slide.slide_type == "analysis" else set()
    scope = _message_scope(slide, slide.message, checked_context)
    # Retain only the independently verified decision. A changed caption
    # grants no source-note privileges and still undergoes numerical checks.
    if changed_caption and changed_caption.message == slide.message:
        scope = {"judgment": changed_caption.judgment}
    issues = []
    for field in ('title', 'message'):
        text = normalize_bound_comparisons(getattr(slide, field), observations, result)
        selected = _on_displayed_series(observations, displayed, copy_text=text) if displayed else observations
        base = slide.model_copy(update={"title": "", "message": "", "bullets": [],
                                        "bullet_observation_ids": [], field: text})
        issues.extend(validator.validate_slide(base, selected, **(scope if field == 'message' else {})))
    scoped = bool(slide.bullet_observation_ids) and len(slide.bullet_observation_ids) == len(slide.bullets)
    bullets = slide.bullets
    if result is not None and slide.slide_type == 'analysis':
        from adaptive_document_agent.agent.review_source_notes import direction_copy
        bullets = direction_copy(slide, plan, result, checked_context=checked_context)
    for index, text in enumerate(bullets):
        original_text = text
        owners_for_text = ([item for item in observations if item.id in slide.bullet_observation_ids[index]]
                           if scoped else observations)
        text = normalize_bound_comparisons(text, owners_for_text, result)
        headline = _on_displayed_series(observations, displayed, copy_text=text) if displayed else observations
        ids = set(slide.bullet_observation_ids[index]) if scoped else {item.id for item in headline}
        selected = [item for item in observations if item.id in ids]
        bullet_scope = scope if slide.bullets[index] == slide.message and (
            not scoped or ids == set(slide.observation_ids)) else {}
        if slide.slide_type in {"summary", "executive_summary"}:
            owners = [candidate for candidate in plan.slides if candidate.slide_type == "analysis"
                      and original_text in {candidate.title, candidate.message}]
            if len(owners) == 1:
                selected = _on_displayed_series(selected, _displayed_ids(owners[0], charts), copy_text=text)
                bullet_scope = _message_scope(owners[0], original_text, checked_context, ids)
        part = slide.model_copy(update={"title": "", "message": "", "bullets": [text],
                                        "bullet_observation_ids": []})
        for issue in validator.validate_slide(part, selected, **bullet_scope):
            if getattr(issue, "target_component", None) == "bullet":
                issue.bullet_index = index
            issues.append(issue)
    return issues
