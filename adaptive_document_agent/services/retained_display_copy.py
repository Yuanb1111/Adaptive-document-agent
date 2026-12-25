"""Recognize exact source-authored copy before applying legacy chart captions."""


def commentary_positions(message, bullets):
    """Keep the first occurrence of each displayed paragraph outside the headline."""
    seen = set()
    for i, text in enumerate(bullets):
        if text.strip() and text.strip() != message.strip() and text not in seen:
            seen.add(text)
            yield i


def audience_slide(slide):
    """Project the compositor's exact commentary while retaining the full plan for audit."""
    positions = list(commentary_positions(slide['message'], slide['bullets']))
    displayed = {**slide, 'bullets':[slide['bullets'][i] for i in positions]}
    bindings = slide.get('bullet_observation_ids')
    if bindings and len(bindings) == len(slide['bullets']):
        displayed['bullet_observation_ids'] = [bindings[i] for i in positions]
        displayed['message_observation_ids'] = list(dict.fromkeys(
            oid for text, ids in zip(slide['bullets'], bindings, strict=True)
            if text.strip() == slide['message'].strip() for oid in ids))
    return displayed


def is_source_authored_message(result, slide):
    """Keep the selected draft visible; publication gates still review it.

    This recognizes authoring provenance, not semantic approval. A changed or
    unrelated message cannot acquire provenance from another selected page.
    """
    from adaptive_document_agent.agent.retained_analysis import selected_record
    record = selected_record(result)
    if not record or not record.get('source_authoring') or len(slide.insight_ids) != 1:
        return False
    decisions = record.get('selection', {}).get('decisions', [])
    message = slide.message.strip()
    def retained_prefix(original):
        # Budget planning can retain a leading sequence of complete sentences.
        # Preserve that actual current copy, without restoring removed detail.
        return bool(message and isinstance(original, str) and (original == message
                    or message.endswith(('.', '!', '?', '。', '！', '？')) and original.startswith(message + ' ')))
    selected = [d['page'] for d in decisions if isinstance(d, dict) and isinstance(d.get('page'), dict)
                and d.get('insight_id') == slide.insight_ids[0] and d.get('decision') == 'include']
    if any(retained_prefix(p.get('message')) for p in selected):
        return True
    if not selected or not record.get('chart_interpretation'):
        return False
    # Calculated direction, assurance and bound date formatting can change
    # the reader caption. Rebuild it from source before accepting a difference.
    from adaptive_document_agent.agent.retained_page_sources import bound_authored_slides
    bound = bound_authored_slides(result, [slide]).get(slide.id)
    return bound is not None and bound.message == slide.message
