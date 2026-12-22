"""Shared category reading decisions never authorize figures or publication."""
import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent import retained_analysis as retained
from adaptive_document_agent.agent.retained_category_scope import (
    CategoryCheck, bind_category_checks, category_passages, checked_schema, scope_passages,
)
from adaptive_document_agent.agent.retained_page_sources import (
    RetainedPage, authored_visible_copy, validate_authored_pages,
)
from adaptive_document_agent.agent.retained_selection_coverage import (
    SelectionCoverageError, review_selection_coverage,
)
from adaptive_document_agent.utils.record_encoding import decode_records
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_source_citations import fixture


NOTE = ('(a) Local routes combine rail and ferry trips.\n'
        '    Shared tickets prevent separate attribution except for reserved seats.')
COPY = ('explains that rail and ferry trips are combined because shared tickets prevent '
        'separate attribution except for reserved seats.')


def joint_draft():
    result, _, draft = fixture()
    result.document.pages[0].text += '\n\n' + NOTE
    for row in result.observations:
        row.category_dimensions = {'route': 'Localroutes'}
    for key in ('another', 'comparison', 'omitted'):
        result.insights.append(result.insights[0].model_copy(update={'id': key}))
        decision = draft.decisions[0].model_copy(deep=True, update={'insight_id': key})
        if key == 'omitted':
            decision.page = None
            decision.decision = 'omit'
        else:
            draft.ordered_insight_ids.append(key)
        draft.decisions.append(decision)
    context = retained.selection_context(result, source_authoring=True)
    return result, context, draft


def check(ids, **changes):
    return CategoryCheck.model_validate(dict(dict(option_id='category-1', insight_ids=ids,
        description=COPY, exclusion_reason=None), **changes))


def payload(messages):
    return decode_records(json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0]))


def test_first_joint_draft_is_expanded_before_review_with_unmodified_sources_and_rows():
    result, context, draft = joint_draft()
    before = result.model_dump(include={'observations', 'insights', 'document'})
    proposal = dict(draft.model_dump(), category_checks=[check(draft.ordered_insight_ids).model_dump()])
    mock = gateway([proposal, dict(accepted=True, reason='Synthetic transport check only.')])
    retained.select_retained_analysis(mock, result)
    assert [entry['operation'] for entry in mock.usage] == [
        'SourceAuthoredAnalysisSelection', 'RetainedSelectionCoverage']
    writer, reviewer = map(payload, mock.client.calls)
    option, = writer['category_passages']
    assert option['label'] == 'Localroutes' and option['scope'] == 'Local routes'
    assert set(option['insight_ids']) == set(draft.ordered_insight_ids) | {'omitted'}
    assert option['text'] == context['source_pages'][0]['text'][option['start']:option['end']] == NOTE
    assert all('primary_calculations' in f for f in writer['findings'])
    assert writer['source_pages'] == reviewer['source_pages'] == context['source_pages']
    assert reviewer['category_passages'] == scope_passages([option], draft.ordered_insight_ids)
    assert not reviewer['copy_validation_errors']
    audit, = [json.loads(w.message) for w in result.validation_warnings if w.code == 'retained_category_reading']
    assert not audit['final_presentation_approval'] and audit['decisions'] == proposal['category_checks']
    assert audit['locations'] == [{k: v for k, v in reviewer['category_passages'][0].items() if k != 'text'}]
    stored = retained.selected_record(result)['selection']
    assert 'category_checks' not in stored
    assert stored == reviewer['proposed_selection']
    for row in stored['decisions']:
        if row['decision'] == 'omit':
            assert 'page' not in row
            continue
        page = RetainedPage.model_validate(row['page'])
        item, = page.source_context
        assert item.scope == option['scope'] and item.description == COPY
        assert item.quote.text == NOTE and item.quote.page == option['page']
        assert COPY in authored_visible_copy(page, [])
        assert not page.companion_ids and not page.context_evidence
    slides = [s for s in retained.compile_retained_analysis(result).slides if s.slide_type == 'analysis']
    assert len(slides) == 3
    for slide in slides:
        assert COPY in ' '.join(slide.bullets)
        assert set(slide.observation_ids) == {o.id for o in result.observations}
    assert result.model_dump(include=set(before)) == before


@pytest.mark.parametrize('change', ['table', 'page', 'axis', 'different_label', 'only_one_owner',
                                    'numeric_row', 'partial_word', 'hyphen', 'noncontiguous', 'overlong'])
def test_unrelated_observations_or_text_do_not_create_shared_proofs(change):
    _, context, _ = joint_draft()
    context['findings'] = context['findings'][:2]
    for index, finding in enumerate(context['findings']):
        finding['observation_ids'] = [context['source_rows'][index]['id']]
    a, b = context['source_rows'][:2]
    source = context['source_pages'][0]
    if change == 'table':
        b['table_id'] = 'unrelated'
        next(o for o in context['observations'] if o['id'] == b['id'])['evidence'][0]['table_id'] = 'unrelated'
    elif change == 'page':
        next(o for o in context['observations'] if o['id'] == b['id'])['evidence'][0]['page'] += 1
    elif change == 'axis':
        b['categories'] = {'service': a['categories']['route']}
    elif change == 'different_label':
        b['categories'] = {'route': 'Intercity'}
    elif change == 'only_one_owner':
        context['findings'][1]['selectable'] = False
    elif change == 'numeric_row':
        source['text'] = 'Local routes    102    103'
    elif change == 'partial_word':
        source['text'] = 'Local routeside services are independent.'
    elif change == 'hyphen':
        source['text'] = 'Local routes-only tickets are separate.'
    elif change == 'noncontiguous':
        source['text'] = 'Local\n\nroutes combine different journeys.'
    else:
        source['text'] = NOTE + ' details' * 250
    assert not category_passages(context)


@pytest.mark.parametrize('defect', ['missing', 'duplicate', 'wrong_passage', 'omitted_owner', 'foreign_owner'])
def test_every_included_owner_needs_one_explicit_decision_even_if_a_quote_is_hidden(defect):
    _, context, draft = joint_draft()
    ids = draft.ordered_insight_ids
    options = category_passages(context)
    pages = {iid: RetainedPage(title='Routes', message='Reported totals.',
        context_evidence=[dict(page=options[0]['page'], text=NOTE)]) for iid in ids}
    before = deepcopy(pages)
    checks = [check(ids)]
    if defect == 'missing':
        checks = [check(ids[:-1])]
    elif defect == 'duplicate':
        checks.append(check(ids[-1:]))
    elif defect == 'wrong_passage':
        checks = [check(ids, option_id='other')]
    else:
        checks.append(check(['omitted' if defect == 'omitted_owner' else 'unrelated']))
    with pytest.raises(ValueError, match='category'):
        bind_category_checks(pages, options, checks)
    assert pages == before


def test_exclusion_cannot_replace_independent_review_or_borrow_another_pages_visible_copy():
    result, context, draft = joint_draft()
    ids = draft.ordered_insight_ids
    options = category_passages(context)
    pages = {d.insight_id: d.page for d in draft.decisions if d.page}
    checks = [check(ids[:-1]), check(ids[-1:], description=None, exclusion_reason='Different service.')]
    bound = bind_category_checks(pages, options, checks, result=result)
    audit, = [json.loads(w.message) for w in result.validation_warnings if w.code == 'retained_category_reading']
    assert audit['decisions'][1]['exclusion_reason'] == 'Different service.'
    assert not audit['final_presentation_approval']
    for d in draft.decisions:
        if d.page:
            d.page = bound[d.insight_id]
    assert not bound[ids[-1]].source_context
    assert bound[ids[0]].source_context[0] is not bound[ids[1]].source_context[0]
    mock = gateway([dict(accepted=False, reason='A limitation is missing.',
        page_issues=[dict(insight_id=ids[-1], reason='The shared tickets also affect this comparison.')])])
    with pytest.raises(SelectionCoverageError) as rejected:
        review_selection_coverage(mock, {**context, 'copy_review_ids': ids[-1:]}, draft, result)
    assert rejected.value.page_issues[0].insight_id == ids[-1]
    wire = payload(mock.client.calls[0])
    assert wire['category_passages'] == scope_passages(options, ids[-1:])
    assert wire['related_audience_copy'] and not retained.selected_record(result)


@pytest.mark.parametrize('defect', ['invented_number', 'wrong_proof', 'over_capacity'])
def test_expansion_never_overrides_quantity_literal_or_page_limits(defect):
    result, context, draft = joint_draft()
    ids = draft.ordered_insight_ids
    pages = {d.insight_id: d.page for d in draft.decisions if d.page}
    if defect == 'over_capacity':
        pages[ids[0]] = RetainedPage(title='Routes', message='Reported totals.', source_context=[
            dict(scope='Tickets', description=COPY, quote=dict(page=1, text=NOTE))] * 8)
        with pytest.raises(ValidationError):
            bind_category_checks(pages, category_passages(context), [check(ids)])
        return
    wording = COPY if defect == 'wrong_proof' else COPY + ' The balance is USD 998877.'
    bound = bind_category_checks(pages, category_passages(context), [check(ids, description=wording)])
    for d in draft.decisions:
        if d.page:
            d.page = bound[d.insight_id]
    if defect == 'wrong_proof':
        bound[ids[0]].source_context[0].quote.text = NOTE.replace('except for', 'including')
    with pytest.raises(ValueError, match='literal quote|source_context|outside its bound evidence'):
        validate_authored_pages(draft, context, result)


def test_missing_or_ambiguous_decisions_cannot_claim_coverage():
    _, _, draft = joint_draft()
    schema = checked_schema(retained.SourceAuthoredAnalysisSelection)
    with pytest.raises(ValidationError, match='category_checks'):
        schema.model_validate(draft.model_dump())
    for description, reason in [(None, None), (COPY, 'Skip'), (None, ' ')]:
        with pytest.raises(ValidationError):
            check(draft.ordered_insight_ids, description=description, exclusion_reason=reason)


def test_duplicate_visible_statement_is_rejected_even_when_supplied_twice_with_real_proof():
    _, context, draft = joint_draft()
    pages = {d.insight_id: d.page for d in draft.decisions if d.page}
    options = category_passages(context)
    checks = [check(draft.ordered_insight_ids)]
    bound = bind_category_checks(pages, options, checks)
    with pytest.raises(ValueError, match='Duplicate visible'):
        bind_category_checks(bound, options, checks)


@pytest.mark.parametrize('stage', ['numeric', 'review'])
def test_strict_selection_stops_before_another_request_and_preserves_the_first_failure(stage):
    result, _, draft = joint_draft()
    ids = draft.ordered_insight_ids
    if stage == 'numeric':
        draft.decisions[0].page.message += ' The balance is USD 998877.'
    proposal = dict(draft.model_dump(), category_checks=[check(ids).model_dump()])
    mock = gateway([proposal, dict(accepted=False, reason='Check attribution.',
        page_issues=[dict(insight_id=iid, reason='A separate result was implied.') for iid in ids])])
    mock.settings.stop_on_first_error = True
    with pytest.raises(ValueError, match='outside its bound evidence' if stage == 'numeric' else 'Check attribution'):
        retained.select_retained_analysis(mock, result)
    assert len(mock.client.calls) == (1 if stage == 'numeric' else 2)
    assert not retained.selected_record(result)
    rejected, = [json.loads(w.message) for w in result.validation_warnings if w.code == 'retained_page_draft_rejected']
    assert rejected['attempt'] == 1
    if stage == 'review':
        assert all(iid in rejected['diagnostic'] for iid in ids)


def test_owned_author_receives_only_its_own_options_and_reuses_the_same_proof_contract():
    from adaptive_document_agent.agent.retained_page_sources import writer_context
    from adaptive_document_agent.agent.retained_source_authoring_parallel import (
        owned_page_schema, owned_source_packet,
    )
    result, context, draft = joint_draft()
    packet, aliases = writer_context(context)
    packet.update(category_passages=category_passages(context), source_row_assurance={})
    owner = draft.ordered_insight_ids[0]
    own = owned_source_packet(packet, result, aliases, owner, draft.ordered_insight_ids)
    options = own['category_passages']
    assert options[0]['insight_ids'] == [owner]
    assert len(packet['category_passages'][0]['insight_ids']) == 4
    from adaptive_document_agent.models.executive_brief import BriefQuote
    schema = checked_schema(owned_page_schema({'ref': BriefQuote(page=options[0]['page'], text=NOTE)}))
    page = schema(title='Local routes', message='Reported totals.', category_checks=[check([owner])])
    expanded = bind_category_checks({owner: page}, options, page.category_checks)
    assert expanded[owner].source_context[0].quote.text == NOTE
    with pytest.raises(ValueError, match='unrelated'):
        bind_category_checks({owner: page}, options, [check(draft.ordered_insight_ids)])
