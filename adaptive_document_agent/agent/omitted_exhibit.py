"""Author a source-backed exhibit explicitly requested by the independent reviewer."""
import re

from .chart_interpretation import native_exhibits
from .report_requirements import instruction_messages
from .retained_analysis import FindingDecision, RetainedAnalysisSelection
from .retained_page_sources import source_row_assurance, writer_context
from .retained_source_authoring_parallel import author_selected_pages, owned_source_packet


def named_exhibits(result, context, record, review):
    if not record.get('chart_interpretation') or review.omissions_accepted:
        return {}
    omitted = {d['insight_id'] for d in record['selection']['decisions'] if d['decision'] == 'omit'}
    named = {f['insight']['id'] for f in context['findings'] if f['selectable'] and f['insight']['id'] in omitted
             and re.search(r'(?<!\w)' + re.escape(f['insight']['id']) + r'(?!\w)', review.omission_reason)}
    if not named:
        return {}
    return {iid:chart for iid, chart in native_exhibits(result, context).items() if iid in named}


def planned_replacement(gateway, candidate, context, proposal, review, chart):
    """Author one new page with the original passage IDs and complete physical evidence."""
    from .chart_interpretation import chart_interpretation_selection
    iid = proposal.include_id
    scoped = dict(context, selection_capacity=1,
                  findings=[f for f in context['findings'] if f['insight']['id'] == iid])
    # A one-page draft must never become the saved draft of the whole report.
    scratch = candidate.model_copy(update={'validation_warnings': list(candidate.validation_warnings)})
    record = chart_interpretation_selection(gateway, scratch, scoped, {iid: chart},
        replacement=dict(reason=proposal.reason, omission=review.omission_reason))
    selection = RetainedAnalysisSelection.model_validate(record['selection'])
    decision, = selection.decisions
    if selection.ordered_insight_ids != [iid] or decision.insight_id != iid or not decision.page:
        raise ValueError('The replacement did not author the reviewed exhibit.')
    return decision, record


def author_omitted_exhibit(gateway, candidate, context, proposal, review):
    iid = proposal.include_id
    packet, aliases = writer_context(context)
    packet['source_row_assurance'] = source_row_assurance(candidate, aliases)
    owned = owned_source_packet(packet, candidate, aliases, iid, [iid])
    reading = set(owned['source_reading_pages'])
    packet['source_pages'] = [p for p in packet['source_pages'] if p['page'] in reading]
    draft = RetainedAnalysisSelection(ordered_insight_ids=[iid], decisions=[
        FindingDecision(insight_id=iid, decision='include', reason=proposal.reason)])
    requirements = instruction_messages(candidate.profile, purpose='writing a reviewed missing exhibit')
    packet['omission_feedback'] = review.omission_reason
    result = author_selected_pages(gateway, candidate, packet, aliases, requirements,
        'Write the decision and qualifications beside the native chart. Address the specific material '
        'countertrend, its date and composition with the exact original rows. Bind each additional component '
        'to its allowed companion row. Attribute management judgments and keep period assurance with its '
        'own date. The native chart displays the entire primary series. ', draft, {})
    decision, = result.decisions
    allowed = next(f['allowed_companion_rows'] for f in packet['findings'] if f['insight']['id'] == iid)
    if any(ref not in allowed for ref in decision.page.companion_ids):
        raise ValueError('The replacement exhibit references a row outside its own source table.')
    decision.page.companion_ids = [aliases[ref] for ref in decision.page.companion_ids]
    return decision
