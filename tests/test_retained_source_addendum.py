"""An isolated qualification can supplement a settled page, never supersede a disputed claim."""
import json

import pytest

from adaptive_document_agent.agent import retained_analysis as retained
from adaptive_document_agent.agent.retained_literal_proof_references import literal_proof_catalog
from adaptive_document_agent.agent.retained_selection_coverage import RetainedSelectionCoverage
from adaptive_document_agent.agent.retained_source_addendum import amend_isolated_source_issue, _located_pages
from adaptive_document_agent.models import DocumentPage
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_source_citations import fixture


@pytest.mark.parametrize('reason,expected', [
    ('source page field 345 and source page field 346', [345, 346]),
    ('physical pp. 345–346', [345, 346]), ('page 782', []),
    ('pages 345 and 347', []), ('pages 346 to 345', []), ('RMB 345 million', []),
])
def test_addendum_requires_explicit_offered_physical_pages(reason, expected):
    assert _located_pages(reason, {345, 346}) == expected


@pytest.mark.parametrize('case', ['accepted','writer_declined','numeric_dispute','missing_qualification',
                                  'distorted_source','foreign_proof','nonqualitative','other_owner','repeated'])
def test_only_independently_accepted_additions_can_change_an_isolated_page(case):
    result, _, selection = fixture()
    owner = selection.ordered_insight_ids[0]
    literal = 'During the reporting period, collections comprised software license fees.'
    result.document.pages.append(DocumentPage(page_number=235, text=literal))
    context = retained.selection_context(result, source_authoring=True)
    context['source_pages'].append({'page':235, 'text':literal})
    before = selection.model_copy(deep=True)
    issue = 'Explain the nature of collections as disclosed on source page field 235.'
    review = RetainedSelectionCoverage(accepted=False, reason='Figures and reporting periods are supported.',
        page_issues=[dict(insight_id='other' if case=='other_owner' else owner, reason=issue)])
    catalog, _ = literal_proof_catalog([dict(page=235,text=literal)])
    description = 'reports that the company collected software license fees.'
    item = dict(scope='the reporting period', description=description, proof_refs=list(catalog))
    if case=='nonqualitative':
        item['description'] += ' Collections totaled USD 674 thousand.'
    if case=='foreign_proof':
        item['proof_refs'] = ['p999_s0_e22']
    verdict = dict(existing_copy_supported=case!='numeric_dispute', all_issues_resolved=case!='missing_qualification',
                   additions_faithful=case!='distorted_source', reason='Independent assessment of the source and frozen claims.')
    gw = gateway([dict(qualifications=None if case=='writer_declined' else [item]), verdict])
    def attempt():
        return amend_isolated_source_issue(gw, selection, context, result, owner, review,
                                           {owner:[issue]} if case=='repeated' else {})
    if case=='foreign_proof':
        with pytest.raises(LLMStructuredOutputError): attempt()
    elif case=='nonqualitative':
        with pytest.raises(ValueError): attempt()
    else:
        assert attempt() == (case=='accepted')
    if case=='accepted':
        page = selection.decisions[0].page
        assert page.source_context[0].quote.text == literal and page.source_context[0].description == description
        assert page.model_copy(update={'source_context':[]}) == before.decisions[0].page
        packet = json.loads(gw.client.calls[-1][-1]['content'].split('\n',1)[1].rsplit('\n',1)[0])
        assert packet['source_pages'] == [dict(page=235,text=literal)]
    else:
        assert selection == before
    if case in {'other_owner','repeated'}:
        assert not gw.usage
    if case in {'accepted','numeric_dispute','missing_qualification','distorted_source'}:
        record = json.loads(result.validation_warnings[-1].message)
        assert record['accepted'] == (case=='accepted') and record['final_presentation_approval'] is False
