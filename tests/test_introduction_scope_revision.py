"""A rejected scope can change once and needs a new review of the complete source."""
import json

import pytest

from adaptive_document_agent.agent.introduction_audience import select_introduction_audience
from adaptive_document_agent.agent.introduction_scope_revision import prior_scope_reading
from adaptive_document_agent.models import ValidationIssue
from tests.introduction_review_helpers import review_payload, review_response
from tests.test_compact_summary_v111 import fixture


class ScopeClient:
    def __init__(self, fault=None, *, resume=False):
        self.calls = []
        self.fault = fault
        self.resume = resume

    def generate_structured(self, messages, schema, **kwargs):
        name = schema.__name__
        self.calls.append(name)
        wire = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
        if name == 'IntroductionAudienceSelection':
            assert not self.resume
            return schema(decisions=[dict(part_id=p['id'], include=True, reason='Service terms.',
                required_meanings=[dict(meaning=p['source_text'].strip())]) for p in wire['parts']])
        if name == 'IntroductionScopeRevision':
            if self.fault == 'stop':
                raise InterruptedError('Simulated interruption after review')
            rows = [dict(part_id=p, keep_meaning_ids=[], reason='The complete reading retains this example.')
                    for p in wire['reviewed_part_ids']]
            if self.fault == 'foreign':
                rows[0]['keep_meaning_ids'] = ['part-7:meaning-1']
            if self.fault == 'duplicate':
                rows.append(rows[0])
            if self.fault == 'unchanged':
                for row in rows:
                    row['keep_meaning_ids'] = [row['part_id'] + ':meaning-1']
            return schema(decisions=rows)
        if self.fault == 'reject' and name == 'IntroductionMeaningResolution':
            raise ValueError('The remaining independent objection could not be resolved')
        assert name == 'IntroductionAudienceReview'
        payload = review_payload(messages)
        if 'scope_revision' in payload:
            assert len(payload['decisions']) == len(payload['source']['parts']) == 8
            assert [d['part_id'] for d in payload['decisions'] if d['include']] == ['part-7']
            assert payload['decisions'][-1]['required_meanings'][0]['source_quote'] == payload['source']['parts'][-1]['source_text']
            assert not payload['scope_revision']['semantic_approval']
            return review_response(schema, messages, accepted=self.fault != 'reject', reason='Fresh full-source review.')
        return review_response(schema, messages, accepted=False, reason='Too many repetitive details.',
            findings=[dict(kind='included_part', part_id=p['id'], source_quote=p['source_text'].strip(),
                           reason='This example can be deferred.') for p in payload['source']['parts'][:-1]])


@pytest.mark.parametrize('fault', [None, 'foreign', 'duplicate', 'unchanged', 'reject'])
def test_reprioritization_is_bounded_and_does_not_approve_changes(fault):
    result, reading, _ = fixture(8)
    reading.max_intro_slides = 1
    client = ScopeClient(fault)
    if fault:
        with pytest.raises(ValueError):
            select_introduction_audience(client, result, reading)
        assert not reading.audience_selection
    else:
        select_introduction_audience(client, result, reading)
        assert reading.audience_part_ids == ['part-7']
    assert client.calls.count('IntroductionScopeRevision') == 1
    assert client.calls.count('IntroductionAudienceReview') == (2 if fault in (None, 'reject') else 1)


@pytest.mark.parametrize('foreign', [False, True])
def test_incomplete_scope_inventory_earns_one_owner_bound_reread(foreign):
    class Client(ScopeClient):
        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == 'IntroductionScopeInventory':
                self.calls.append(schema.__name__)
                assert len(schema.model_fields) == 7
                return schema(**{key:dict(keep_meaning_ids=['part-7:meaning-1'] if foreign else [],
                    reason='Example retained in the complete reading.') for key in schema.model_fields})
            response = super().generate_structured(messages, schema, **kwargs)
            if schema.__name__ == 'IntroductionScopeRevision':
                response.decisions.pop()
            return response

    result, reading, _ = fixture(8)
    reading.max_intro_slides = 1
    client = Client()
    if foreign:
        with pytest.raises(ValueError, match='distinct assertions'):
            select_introduction_audience(client, result, reading)
        assert not reading.audience_selection
    else:
        select_introduction_audience(client, result, reading)
        assert reading.audience_part_ids == ['part-7']
    assert client.calls.count('IntroductionScopeInventory') == 1
    assert client.calls.count('IntroductionAudienceReview') == (1 if foreign else 2)
    audit, = [e['introduction_scope_inventory'] for e in reading.plan_audits if 'introduction_scope_inventory' in e]
    assert not audit['semantic_approval'] and len(audit['rejected']['decisions']) == 6


@pytest.mark.parametrize('corrupt', [None, 'digest', 'purpose'])
def test_resume_checks_previous_bound_draft_before_reusing_it(corrupt):
    result, reading, _ = fixture(8)
    reading.max_intro_slides = 1
    with pytest.raises(InterruptedError):
        select_introduction_audience(ScopeClient('stop'), result, reading)
    if corrupt == 'digest':
        next(e['introduction_audience_review'] for e in reading.plan_audits if
             'introduction_audience_review' in e)['selection_digest'] = 'stale'
    if corrupt == 'purpose':
        result.profile.document_purpose = 'A different audience purpose.'
    client = ScopeClient(resume=not corrupt)
    select_introduction_audience(client, result, reading)
    assert client.calls[0] == ('IntroductionAudienceSelection' if corrupt else 'IntroductionScopeRevision')
    assert reading.audience_part_ids == ['part-7']


@pytest.mark.parametrize('changed', [None, 'document', 'budget', 'source', 'pages', 'version', 'accepted'])
def test_retry_reading_requires_exact_current_sources_and_budget(changed):
    result, current, _ = fixture(2)
    old = current.model_copy(deep=True)
    if changed == 'document':
        old.document_sha256 = 'another-file'
    elif changed == 'budget':
        old.max_intro_slides = 3
    elif changed == 'source':
        old.parts[0].source_text += ' Not part of the original.'
    elif changed == 'pages':
        old.source_pages = [2]
    elif changed == 'version':
        old.version = 'older-reading'
    elif changed == 'accepted':
        old.audience_selection = {'independent_review': {'accepted': True}}
    result.validation_warnings.append(ValidationIssue(code='introduction_selection_retry_input',
        severity='info', stage='presentation', message=old.model_dump_json()))
    restored = prior_scope_reading(result, current, current.max_intro_slides)
    if changed:
        assert restored is None
    else:
        assert restored == old


@pytest.mark.parametrize('changed', [None, 'document', 'text', 'parts', 'page', 'version'])
def test_read_only_checkpoint_never_restores_old_approval_or_copy(changed):
    result, old, _ = fixture(2)
    current = old.model_copy(deep=True, update={'parts': [], 'decisions': [], 'plan_audits': []})
    old.status = 'complete'
    old.audience_selection = {'independent_review': {'accepted': True}}
    old.audience_part_ids = ['part-0']
    old.plan_audits.append({'compact_semantic_review': {'accepted': True}})
    if changed == 'document':
        old.document_sha256 = 'another-file'
    elif changed == 'text':
        old.source_blocks[0].text += ' Changed.'
    elif changed == 'parts':
        old.parts.pop()
    elif changed == 'page':
        old.source_pages = [2]
    elif changed == 'version':
        old.version = 'older'
    result.validation_warnings.append(ValidationIssue(code='introduction_reading_retry_input',
        severity='info', stage='presentation', message=old.model_dump_json()))
    restored = prior_scope_reading(result, current, current.max_intro_slides)
    if changed:
        assert restored is None
    else:
        assert restored.parts == old.parts and restored.read_audits == old.read_audits
        assert not restored.decisions and not restored.plan_audits
        assert not restored.audience_selection and restored.audience_part_ids is None


@pytest.mark.parametrize('case', ['accepted', 'rejected', 'changed', 'reused'])
def test_last_bound_meaning_retry_requires_new_review_and_exact_context(case):
    from adaptive_document_agent.agent.introduction_recovery import MAX_SEMANTIC_REVIEWS

    class Client(ScopeClient):
        def generate_structured(self, messages, schema, **kwargs):
            name = schema.__name__
            self.calls.append(name)
            if name == 'IntroductionAudienceSelection':
                if self.resume:
                    raise InterruptedError('New selection required')
                return schema(decisions=[dict(part_id='part-0', include=True, reason='Service terms.',
                    required_meanings=[dict(meaning='All services are always available.')])])
            if name == 'IntroductionMeaningRevision' and not self.resume:
                raise InterruptedError('Initial writer stopped')
            if name == 'IntroductionMeaningResolution':
                return schema(edits=[dict(meaning_id='part-0:meaning-1',
                    required_meanings=[dict(meaning=reading.parts[0].source_text.strip())])],
                    finding_dispositions=[dict(finding_id='finding-0', classification='unsupported_assertion',
                        action='corrected', referenced_meaning_ids=['part-0:meaning-1'], reason='Use exact scope.')])
            assert name == 'IntroductionAudienceReview'
            if self.resume and case == 'accepted':
                return review_response(schema, messages, accepted=True, reason='Source confirmed.')
            m = review_payload(messages)['current_meanings'][0]
            return review_response(schema, messages, accepted=False, reason='Check source scope.',
                repair_scope='meanings', findings=[dict(kind='meaning', issue_type='unsupported_assertion',
                    part_id=m['part_id'], meaning_id=m['meaning_id'], current_meaning=m['meaning'],
                    source_quote=m['source_quote'], reason='Preserve scope.')])

    result, reading, _ = fixture(1)
    with pytest.raises(InterruptedError):
        select_introduction_audience(Client(), result, reading)
    old = next(e['introduction_audience_review'] for e in reading.plan_audits if 'introduction_audience_review' in e)
    old['round'] = MAX_SEMANTIC_REVIEWS
    if case == 'changed':
        old['selection_digest'] = 'stale'
    if case == 'reused':
        reading.plan_audits.append({'introduction_meaning_retry': {}})
    client = Client(resume=True)
    if case in {'changed', 'reused'}:
        with pytest.raises(InterruptedError, match='New selection'):
            select_introduction_audience(client, result, reading)
        assert not reading.audience_selection
        return
    if case == 'accepted':
        select_introduction_audience(client, result, reading)
        assert reading.audience_part_ids == ['part-0']
    else:
        with pytest.raises(ValueError, match='not independently accepted'):
            select_introduction_audience(client, result, reading)
        assert not reading.audience_selection
    assert client.calls == ['IntroductionMeaningResolution', 'IntroductionAudienceReview']


@pytest.mark.parametrize('fault', [None, 'repeated_claim', 'unbound', 'same_digest', 'no_edit', 'duplicate'])
def test_followup_retry_must_address_a_new_untouched_claim(fault):
    from adaptive_document_agent.agent.introduction_scope_revision import _fresh_meaning_retry
    from adaptive_document_agent.agent.introduction_audience_review import IntroductionAudienceReview
    first, second = 'A first observation.', 'Two separate observations.'
    def rejection(text, digest, kind):
        return IntroductionAudienceReview(accepted=False, reason='Check the original scope.',
            selection_digest=digest, repair_scope='meanings', findings=[dict(
                kind='meaning', part_id='owner', meaning_id='owner:meaning-1', current_meaning=text,
                source_quote='Source description and further details.', reason='Separate the claims.',
                issue_type=kind)])
    prior = dict(status='bound', binding_errors=[], selection_digest='original', context_identity='same',
        review=rejection(first, 'original', 'unsupported_assertion').model_dump(),
        decisions=[dict(part_id='owner', required_meanings=[
            dict(meaning=t, source_quote='Source description and further details.') for t in (first, second)])])
    marker = dict(introduction_meaning_retry=dict(rejected_selection_digest='original', semantic_approval=False))
    events = [dict(introduction_audience_review=prior), marker, dict(
        introduction_meaning_resolution=dict(status='protocol_validated', changed=fault != 'no_edit'))]
    if fault == 'duplicate':
        events.append(marker)
    if fault == 'unbound':
        prior['binding_errors'] = ['bad address']
    digest = 'original' if fault == 'same_digest' else 'new'
    verdict = rejection(first if fault == 'repeated_claim' else second, digest, 'atomicity')
    assert _fresh_meaning_retry(events, dict(selection_digest=digest, context_identity='same'), verdict) is (fault is None)
