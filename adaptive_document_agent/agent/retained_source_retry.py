"""Repair rejected retained copy while preserving the completed report shell."""
import json

from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
from .retained_analysis import (
    SELECTION_CODE, RetainedAnalysisSelection, selected_record, selection_context,
    fingerprint, findings, _validate_selection,
)


def restore_reviewed_copy(result, verdict):
    """Try bound labels, exact source notes or repeated prefixes before paid rewriting.

    The caller checks the rejected review fingerprint and selection. Work on a
    separate plan and commit only a complete repair for another independent review.
    """
    from .chart_comparison_copy import complete_reporting_subjects, remove_repeated_annual_prefix
    from .chart_section_repair import repair_chart_section
    from .retained_page_sources import bound_authored_context
    from .review_source_notes import apply_review_notes
    from .review_note_order import requested_note_visible
    from adaptive_document_agent.services.presentation_editorial import stamp_editorial_review

    rejected = {v.slide_id: v for v in verdict.verdicts if not v.accepted}
    record = selected_record(result) or {}
    if (not rejected or not verdict.omissions_accepted or not record.get('chart_interpretation')
            or any(v.assurance_changes for v in verdict.verdicts)):
        return False
    candidate = result.model_copy(update={'presentation_plan': result.presentation_plan.model_copy(deep=True),
                                          'validation_warnings': list(result.validation_warnings)})
    bound = bound_authored_context(candidate, candidate.presentation_plan)
    if not rejected.keys() <= bound.keys():
        return False
    pages = {d.insight_id: d.page for d in RetainedAnalysisSelection.model_validate(record['selection']).decisions}
    requested = {v.slide_id: [n for n in [v.source_note, *(v.additional_source_notes or [])] if n]
                 for v in rejected.values() if v.source_note or v.additional_source_notes}
    notes = record.get('review_source_notes', {})
    missing = {s.id for s in candidate.presentation_plan.slides if s.id in requested
               and any(n.model_dump(exclude_none=True) not in notes.get(s.insight_ids[0], [])
                       for n in requested[s.id])}
    if missing:
        if apply_review_notes(candidate, verdict) != missing:
            return False
        notes = selected_record(candidate).get('review_source_notes', {})
    for slide in candidate.presentation_plan.slides:
        if slide.id not in rejected:
            continue
        owner, = slide.insight_ids
        if slide.id not in requested:
            from .closing_balance_dates import repair_closing_dates
            if repair_closing_dates(candidate, slide, rejected[slide.id].reason):
                continue
        repaired = repair_chart_section(candidate, slide, pages[owner], rejected[slide.id].reason)
        original = bound[slide.id].reported_paragraphs
        drivers = pages[owner].source_context
        if slide.id not in missing and 'Reports ' in rejected[slide.id].reason:
            completed = complete_reporting_subjects(original, drivers)
            if completed != original:
                slide.bullets[1:1+len(original)] = completed
                repaired = True
        if slide.id in requested:
            if any(not requested_note_visible(n, notes.get(owner, []), slide.bullets)
                   for n in requested[slide.id]):
                return False
            if not repaired and slide.id not in missing:
                return False
            continue
        if repaired:
            continue
        revised = remove_repeated_annual_prefix(original, drivers)
        changes = [before for before, after in zip(original, revised, strict=True) if before != after]
        if not changes or any(line.partition(', the source reports ')[0] not in rejected[slide.id].reason
                              for line in changes):
            return False
        slide.bullets[1:1+len(original)] = revised
    if not rejected.keys() <= bound_authored_context(candidate, candidate.presentation_plan).keys():
        return False
    PresentationPlanValidator().validate(candidate.presentation_plan, candidate)
    result.presentation_plan = stamp_editorial_review(candidate.presentation_plan, candidate, origin='repaired')
    result.charts = candidate.charts
    result.validation_warnings = candidate.validation_warnings
    return True


def repair_retained_source_copy(gateway, result, previous=None, *, driver_wording_only=False, review_feedback=None,
                               only_findings=None):
    from .retained_selection_feedback import retain_selection_feedback, publication_copy_questions
    from .retained_page_sources import (
        writer_context, source_row_assurance, validate_authored_pages, AuthoredPageErrors,
        authored_message,
    )
    from .retained_page_revision import revise_retained_pages
    issue = review_feedback or retain_selection_feedback(result if previous is None else previous,
                                      live_review=previous is None)
    if issue is None:
        raise ValueError('The retained source correction has no bound reviewer feedback.')
    feedback = json.loads(issue.message)
    # The narrow pass edits existing drivers in a page the reviewer has just
    # read. Older questions may concern siblings the latest verdict supports.
    issues = publication_copy_questions(previous if previous is not None else result, feedback,
                                        include_history=not driver_wording_only)
    if only_findings is not None:
        issues = {iid:reasons for iid,reasons in issues.items() if iid in only_findings}
    if not issues:
        raise ValueError('The source correction must identify rejected retained pages.')
    context = selection_context(result, source_authoring=True)
    packet, aliases = writer_context(context)
    packet['source_row_assurance'] = source_row_assurance(result, aliases)
    reverse = {value: key for key, value in aliases.items()}
    record = selected_record(result)
    selection = RetainedAnalysisSelection.model_validate(record['selection'])
    linked = findings(result, allow_new_copy=True)
    from .reported_source_context import (reported_source_components,observation_context_labels,
        source_context_paragraphs,source_context_scope_prefixes,qualified_source_statement)
    from adaptive_document_agent.services.calendar_claims import bound_period_dates
    from .cited_table_coordinates import context_calendar_dates
    original_parts={}
    original_drivers={}
    original_evidence={}
    published_descriptions = {}
    for decision in selection.decisions:
        if decision.decision!='include' or decision.page is None:
            continue
        original_drivers[decision.insight_id]=decision.page.source_context
        original_evidence[decision.insight_id]=decision.page.context_evidence
        ids=linked[decision.insight_id][1] | set(decision.page.companion_ids)
        periods=[o.period for o in result.observations if o.id in ids and o.period]
        dates=context_calendar_dates(decision.page, result.document.pages)
        text=authored_message(decision.page,[*periods,*dates])
        original_parts[decision.insight_id]=reported_source_components(
            text,decision.page.all_context_evidence,periods=[*periods,*dates],
            labels=observation_context_labels([o for o in result.observations if o.id in ids]),
            declared=decision.page.source_context,source_pages=result.document.pages)
        main,parts=original_parts[decision.insight_id]
        scopes=source_context_scope_prefixes(decision.page.source_context,[*periods,*dates])
        rendered = {}
        original_parts[decision.insight_id]=(main,source_context_paragraphs(
            parts,scope_prefixes=scopes,rendered_statements=rendered))
        if decision.insight_id in issues and decision.page.source_context:
            published_descriptions[decision.insight_id] = {
                f'context-{i}': rendered[bound_period_dates(qualified_source_statement(item), [*periods, *dates])]
                for i, item in enumerate(decision.page.source_context)}
    draft = selection.model_dump(mode='json')
    for decision in draft['decisions']:
        if decision['page']:
            decision['page']['companion_ids'] = [reverse.get(k, k) for k in decision['page']['companion_ids']]
    previous_contract = feedback['rejected'].get('diagnostic', '')
    failure = (previous if previous is not None else result).failure_details
    if failure.get('error_type') in {'LLMStructuredOutputError', 'LLMTransportError'}:
        # The attempt diagnostic remains in feedback. It is not a new
        # source objection against every page on a resumed writer request.
        previous_contract = 'Original-page review failed'
    calculation_bindings = {}
    planned = record.get('fact_protocol') == 2
    original_record = record
    if planned:
        from copy import deepcopy
        from .exhibit_revision import revise_planned
        record = deepcopy(record)
        revised = revise_planned(gateway, result, context, selection, record, linked, issues, driver_wording_only)
    elif driver_wording_only:
        from .chart_driver_wording import revise_driver_wording
        from .review_located_pages import review_page_numbers, keep_used_review_pages
        located = {iid: review_page_numbers(result, feedback['earlier_page_issues'].get(iid, [])) for iid in issues}
        revised = revise_driver_wording(gateway, result, selection, issues,
                                      primary_by_insight={iid:linked[iid][1] for iid in issues},
                                      calculation_bindings=calculation_bindings, review_pages=located)
        keep_used_review_pages(result, context, record, revised, located)
    elif record.get('chart_interpretation'):
        from .chart_interpretation import revise_chart_pages
        from .chart_driver_wording import revise_quoted_chart_descriptions
        revised = revise_quoted_chart_descriptions(gateway, result, selection, linked, context,
                                                   {iid:reasons for iid,reasons in feedback.get('earlier_page_issues', {}).items()
                                                    if iid in issues})
        remaining = {iid: reasons for iid, reasons in issues.items() if iid not in revised}
        if remaining:
            revised.update(revise_chart_pages(gateway, result, context, selection, linked, remaining))
    else:
        revised = revise_retained_pages(gateway, result, packet, aliases, draft, issues,
                                       earlier_issues={iid: [previous_contract] for iid in issues}
                                       if previous_contract else None,
                                       preserve_numeric_inputs=True, published_descriptions=published_descriptions)
    for decision in selection.decisions:
        if decision.insight_id not in revised:
            continue
        page = revised[decision.insight_id]
        page.companion_ids = [aliases.get(k, k) for k in page.companion_ids]
        if not set(decision.page.companion_ids) <= set(page.companion_ids):
            raise ValueError('A local publication-copy correction cannot remove retained numeric inputs.')
        decision.page = page
    _validate_selection(selection, context)
    judgments = None
    if planned:
        from .exhibit_declarations import restored_decisions
        judgments = restored_decisions(selection, record, context,
            displays={iid: (result, fields[1]) for iid, fields in linked.items()})
    try:
        validate_authored_pages(selection, context, result, judgments=judgments)
    except AuthoredPageErrors as failure:
        if planned:
            editable = failure.message_directions.keys() | failure.source_context_errors.keys()
            if ((driver_wording_only and failure.message_directions) or not editable
                    or editable != failure.by_insight.keys()
                    or not failure.by_insight.keys() <= revised.keys()
                    or getattr(getattr(gateway, "settings", None), "stop_on_first_error", False)):
                raise
            corrections = revise_planned(gateway, result, context, selection, record, linked,
                {iid: issues[iid] for iid in failure.by_insight}, False, wording_errors=failure)
            for decision in selection.decisions:
                if decision.insight_id in corrections:
                    decision.page = corrections[decision.insight_id]
            revised.update(corrections)
            judgments = restored_decisions(selection, record, context,
                displays={iid: (result, fields[1]) for iid, fields in linked.items()})
        else:
            rejected = failure.source_context_errors
            if (not driver_wording_only or not rejected or rejected.keys() != failure.by_insight.keys()
                    or not rejected.keys() <= revised.keys() or any(
                        not p.get('unbound_quantity_in_description') or p.get('invalid_scope')
                        for problems in rejected.values() for p in problems)):
                raise
            from .chart_driver_wording import repair_wording_quantities
            for decision in selection.decisions:
                iid = decision.insight_id
                if iid not in rejected:
                    continue
                ids = linked[iid][1] | set(decision.page.companion_ids)
                decision.page = repair_wording_quantities(gateway, decision.page, rejected[iid],
                    [o for o in result.observations if o.id in ids], context['source_pages'],
                    result.profile.report_requirements, issues[iid])
                revised[iid] = decision.page
        _validate_selection(selection, context)
        validate_authored_pages(selection, context, result, judgments=judgments)
    updated = {**record, 'input_fingerprint': fingerprint(context),
               'selection': selection.model_dump(mode='json', exclude_none=True)}
    # Publish a selection and its matching slide text together. In particular,
    # a failed edit must not leave the retry checkpoint pointing to new text
    # while its presentation still contains the old paragraphs.
    prior_plan = result.presentation_plan.model_copy(deep=True)
    warning_count = len(result.validation_warnings)
    try:
        _publish_revised_copy(result, issue, original_record, updated, context, selection, revised,
                              original_parts, original_drivers, original_evidence, calculation_bindings)
    except Exception:
        result.presentation_plan = prior_plan
        del result.validation_warnings[warning_count:]
        raise


def _publish_revised_copy(result, issue, record, updated, context, selection, revised,
                          original_parts, original_drivers, original_evidence, calculation_bindings):
    from .retained_page_sources import page_bindings, context_evidence_pages
    if record.get('review_source_notes'):
        updated['review_source_notes'] = dict(record['review_source_notes'])
    linked = findings(result, allow_new_copy=True)
    by_id = {o.id: o for o in result.observations}
    from adaptive_document_agent.services.source_citations import evidence_pages
    for slide in result.presentation_plan.slides:
        previous_message = slide.message
        if record.get('chart_interpretation') and slide.slide_type == 'analysis':
            from .chart_publication import reader_balance
            bound = [by_id[k] for k in slide.observation_ids]
            slide.message = reader_balance(slide.message, bound, context['source_rows'])
            slide.bullets = [reader_balance(part, bound, context['source_rows']) for part in slide.bullets]
        if slide.slide_type != 'analysis' or len(slide.insight_ids) != 1 or slide.insight_ids[0] not in revised:
            continue
        iid = slide.insight_ids[0]
        insight, primary, _ = linked[iid]
        page = next(d.page for d in selection.decisions if d.insight_id == iid)
        title, copy, ids, reported = page_bindings(page, insight, primary, context, result,
                                                  with_source_context=True)
        # Native source assurance can append a separate coverage bullet. Its
        # evidence bindings must survive an edit of the authored main copy.
        old=original_parts[iid]
        owned_count=1+len(old[1])
        old_bullets=[old[0],*old[1]]
        acceptable=[old_bullets]
        note_rows = []
        if record.get('chart_interpretation'):
            from .chart_publication import bound_reader_copy, distinct_table_rows, reader_copy
            original_observations=[by_id[k] for k in slide.observation_ids]
            from .chart_comparison_copy import display_driver_scopes, published_driver_scopes
            current_main,current_parts=reader_copy(old[0],old[1],original_drivers[iid],
                original_observations,context['source_rows'],result=result,legacy_scopes=True)
            acceptable.append([current_main,*current_parts])
            acceptable.append([current_main,*display_driver_scopes(current_parts,original_drivers[iid],legacy=True)])
            earlier_parts = published_driver_scopes(current_parts,original_drivers[iid],previous=True)
            acceptable.append([current_main,*earlier_parts])
            published, published_parts = reader_copy(old[0], old[1], original_drivers[iid],
                original_observations, context['source_rows'], result=result)
            acceptable.append([published,*published_parts])
            from .chart_comparison_copy import complete_reporting_subjects, remove_repeated_annual_prefix
            concise = remove_repeated_annual_prefix(published_parts, original_drivers[iid])
            acceptable.append([published, *concise])
            completed = complete_reporting_subjects(concise, original_drivers[iid])
            acceptable.append([published, *completed])
            from .exhibit_quotations import revision_notes
            from .review_source_notes import with_source_notes
            old_notes, notes = revision_notes(record, updated, iid)
            if old_notes:
                for base in (completed, concise, published_parts):
                    try:
                        noted, _ = with_source_notes(base, set(), old_notes, result,
                                                     original_drivers[iid], original_observations,
                                                     context_evidence=original_evidence[iid])
                    except ValueError:
                        continue
                    owned_count = 1 + len(noted)
                    acceptable = [[published, *noted]]
                    if published != current_main and ' negative from ' not in old[0]:
                        from .chart_series_context import reader_cash_use
                        if reader_cash_use(current_main, original_observations,
                                           context['source_rows'], result) == published:
                            acceptable.append([current_main, *noted])
                    if slide.bullets[:owned_count] in acceptable:
                        break
                else:
                    raise ValueError('Local copy correction requires the original reviewed disclosures.')
            if published != current_main and 'became ' in old[0] and ' negative from ' in old[0]:
                signed,signed_parts=reader_copy(old[0],old[1],original_drivers[iid],original_observations,
                    context['source_rows'],result=result,signed_cash_caption=True)
                acceptable.append([signed,*signed_parts])
            acceptable.append([published,*published_driver_scopes(current_parts,original_drivers[iid])])
            if published != current_main:
                acceptable.append([published,*earlier_parts])
            prior_main,prior_parts=reader_copy(old[0],old[1],original_drivers[iid],original_observations,context['source_rows'])
            acceptable.append([prior_main,*prior_parts])
            from adaptive_document_agent.validation.flow_date_notation import expand_bound_flow_captions
            acceptable.append([expand_bound_flow_captions(prior_main, original_observations, result),*prior_parts])
            from .chart_publication import original_period_paragraphs, reader_driver_windows
            expanded = acceptable[-1][0]
            acceptable.append([expanded, *original_period_paragraphs(
                old[1], original_drivers[iid], original_observations, result)])
            acceptable.append([expanded, *reader_driver_windows(
                prior_parts, original_drivers[iid], original_observations, result)])
            rows = [by_id[k] for k in ids]
            copy, reported, ids = bound_reader_copy(copy, reported, page.source_context,
                                                   rows, context['source_rows'], result, protected_notes=notes or ())
            if notes:
                from .review_source_notes import revised_source_notes
                revised_notes = revised_source_notes(notes, reported)
                reported, ids = with_source_notes(reported, ids, revised_notes, result,
                                                  page.source_context, rows, bullet_rows=note_rows,
                                                  context_evidence=page.context_evidence)
                review_count = len(record.get('review_source_notes', {}).get(iid, ()))
                if review_count:
                    updated['review_source_notes'][iid] = revised_notes[-review_count:]
        if not set(slide.observation_ids) <= ids:
            raise ValueError('Local copy correction removed its compiled observation scope.')
        if not slide.bullets or slide.bullets[:owned_count] not in acceptable:
            raise ValueError('Local copy correction requires the original authored first bullet.')
        if record.get('chart_interpretation') and slide.visual_blocks and all(b.role=='table' for b in slide.visual_blocks):
            table_ids=list(dict.fromkeys(k for b in slide.visual_blocks for k in b.observation_ids))
            kept=set(distinct_table_rows([by_id[k] for k in table_ids]))
            for block in slide.visual_blocks:
                block.observation_ids=[k for k in block.observation_ids if k in kept]
            slide.visual_blocks=[b for b in slide.visual_blocks if b.observation_ids]
        slide.title, slide.message = title, copy
        if record.get('chart_interpretation'):
            from .chart_series_context import selected_rate
            rate = selected_rate(result, insight, primary)
            if rate and (rate[1] in copy or rate[1] in page.message) and rate[0] not in slide.calculation_ids:
                slide.calculation_ids.append(rate[0])
            slide.calculation_ids = list(dict.fromkeys([*slide.calculation_ids,*calculation_bindings.get(iid, [])]))
            if len(slide.calculation_ids) > 12:
                raise ValueError('Retained finding exceeds complete calculation capacity')
        slide.bullets = [copy,*reported,*slide.bullets[owned_count:]]
        slide.observation_ids = sorted(ids)
        slide.bullet_observation_ids = [sorted(ids),*[[] for _ in range(len(reported)-len(note_rows))],*note_rows,
                                       *slide.bullet_observation_ids[owned_count:]]
        slide.section_title = slide.analytical_question = title
        slide.source_pages = sorted(set(evidence_pages(insight, [by_id[k] for k in ids], document=result.document))
                                    | context_evidence_pages(page, context, result))
        for theme in result.presentation_plan.themes:
            if theme.id == slide.theme_id:
                if theme.insight_ids == slide.insight_ids and theme.rationale == previous_message:
                    theme.rationale = copy
                theme.title = theme.question = title
                theme.observation_ids = sorted(ids)
                theme.source_pages = list(slide.source_pages)
    result.validation_warnings.extend([issue, ValidationIssue(code=SELECTION_CODE,
        stage='presentation', severity='info', message=json.dumps(updated, ensure_ascii=False))])
    PresentationPlanValidator().validate(result.presentation_plan, result)
    from adaptive_document_agent.services.presentation_editorial import stamp_editorial_review
    result.presentation_plan = stamp_editorial_review(result.presentation_plan, result, origin='repaired')
