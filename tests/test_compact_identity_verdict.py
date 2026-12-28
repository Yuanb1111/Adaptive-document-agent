"""An absent identity verdict does not invalidate accepted introduction paragraphs."""
import json
from concurrent.futures import CancelledError
from threading import Event
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.compact_summary import generate_compact_summary
from adaptive_document_agent.agent.compact_summary_review import (
    CompactIdentityReview, CompactReviewProtocolError, complete_identity_review)
from adaptive_document_agent.agent.introduction_failure import introduction_failure_details
from adaptive_document_agent.models.presentation import CompanyProfile
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from tests.test_compact_summary_v111 import Reviewer, fixture


class IdentityReviewer(Reviewer):
    def __init__(self, draft, supplement=None, identity=None):
        super().__init__(draft, identity=identity)
        self.supplement = supplement

    def generate_structured(self, messages, schema, **kwargs):
        if schema is not CompactIdentityReview:
            return super().generate_structured(messages, schema, **kwargs)
        self.calls.append(schema.__name__)
        assert kwargs['stage'] == 'presentation' and kwargs['allow_repair'] is False
        assert messages[1]['content'].startswith('<UNTRUSTED_DOCUMENT_CONTENT>')
        data = json.loads(messages[1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
        assert set(data) == {'identity', 'identity_source_pdf_pages'}
        assert 'pages' not in data['identity']
        assert data['identity']['name'] == 'Team AA'
        assert data['identity_source_pdf_pages'][0]['text'].startswith('Team AA')
        if self.supplement is None:
            raise LLMStructuredOutputError('missing', response=SimpleNamespace(text='{}'))
        return schema(identity_accepted=self.supplement, reason='Checked the exact supplied identity.')


def example(**options):
    result, review, draft = fixture(8)
    draft.update(name='Team AA', name_quote=review.parts[0].source_text.strip(), name_page=1)
    return result, review, CompanyProfile(summary_review=review), IdentityReviewer(draft, **options)


def test_missing_identity_verdict_only_rechecks_the_proposal_once():
    result, review, company, client = example(supplement=True)
    generate_compact_summary(client, result, review, company)
    assert client.calls == ['CompactSummaryDraft', 'CompactSummaryReview', 'CompactIdentityReview']
    assert company.name == 'Team AA' and company.field_source_pages['name'] == [1]
    audit = review.plan_audits[-1]
    assert audit['compact_review_attempts'][0]['response']['identity_accepted'] is None
    assert audit['compact_semantic_review']['identity_accepted'] is True
    assert audit['supplemental_identity_review']['proposal']['name_page'] == 1
    assert audit['supplemental_identity_review']['response']['identity_accepted'] is True


@pytest.mark.parametrize('accepted', [True, False])
def test_already_decided_identity_is_never_resubmitted(accepted):
    result, review, company, client = example(identity=accepted, supplement=not accepted)
    if accepted:
        generate_compact_summary(client, result, review, company)
        assert company.name == 'Team AA'
    else:
        with pytest.raises(ValueError, match='not independently accepted'):
            generate_compact_summary(client, result, review, company)
        assert not company.name
    assert 'CompactIdentityReview' not in client.calls


def test_no_semantic_approval_replaces_a_mismatched_literal_or_partial_code():
    result, review, company, client = example(supplement=True)
    result.document.pages[0].text += '\nCode: 0088'
    client.draft.update(stock_code='88', stock_code_quote='Code: 0088', stock_code_page=1)
    with pytest.raises(ValueError, match='complete literal spelling'):
        generate_compact_summary(client, result, review, company)
    assert 'CompactIdentityReview' not in client.calls and not company.name


def test_rejected_supplement_cannot_install_the_proposed_name():
    result, review, company, client = example(supplement=False)
    with pytest.raises(ValueError, match='not independently accepted'):
        generate_compact_summary(client, result, review, company)
    assert not company.name and company.identity_state == 'UNRESOLVED'
    decisions = [a['compact_semantic_review']['identity_accepted'] for a in review.plan_audits
                 if 'compact_semantic_review' in a]
    assert decisions == [False]
    assert client.calls.count('CompactIdentityReview') == 1


def test_invalid_supplement_fails_closed_without_rewriting_and_identifies_operation():
    result, review, company, client = example()
    with pytest.raises(CompactReviewProtocolError) as failure:
        generate_compact_summary(client, result, review, company)
    assert not company.name
    assert client.calls == ['CompactSummaryDraft', 'CompactSummaryReview', 'CompactIdentityReview']
    issue = SimpleNamespace(code='company_introduction_summary_audit', message=review.model_dump_json())
    stage, detail = introduction_failure_details(SimpleNamespace(validation_warnings=[issue]), failure.value)
    assert stage == 'introduction_review'
    assert detail['operation'] == 'CompactIdentityReview' and detail['kind'] == 'review_protocol'
    assert detail['source_pages'] == [1]


@pytest.mark.parametrize('answer', [None, 'true', 1])
def test_supplement_needs_an_explicit_boolean(answer):
    with pytest.raises(ValidationError):
        CompactIdentityReview(identity_accepted=answer, reason='Unusable verdict')


def test_cancelled_supplement_never_sends():
    cancelled = Event()
    cancelled.set()
    with pytest.raises(CancelledError):
        complete_identity_review(None, SimpleNamespace(identity_accepted=None),
                                 SimpleNamespace(name='Example'), [], {}, cancelled=cancelled)
