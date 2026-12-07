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
