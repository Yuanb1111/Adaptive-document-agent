from hashlib import sha256
import pytest

from adaptive_document_agent.agent.review_located_pages import extend_review_sources, review_page_numbers
from tests.test_compact_summary_v111 import fixture


def test_reviewer_locator_opens_only_original_pages_with_matching_hash():
    result, _, _ = fixture(2)
    p = result.document.pages[0]
    p.text = 'The original record explains the timing of the change.'
    n = p.page_number
    assert review_page_numbers(result, [f'Source page {n} attributes the change to timing.']) == {n}
    assert not review_page_numbers(result, ['The value 1 increased to 12.', 'Source page 98765.'])
    sources = [dict(page=900, text='Already supplied')]
    record = dict(document_sha256=result.document.sha256, page_hashes={str(n):sha256(p.text.encode()).hexdigest()})
    assert [x['page'] for x in extend_review_sources(result, sources, record)] == [n,900]
    assert extend_review_sources(result,sources,{**record,'document_sha256':'wrong'}) == sources
    p.text += ' Changed.'
    assert extend_review_sources(result,sources,record) == sources


def test_supplement_cannot_cite_a_passage_outside_the_review_pages():
    from adaptive_document_agent.agent.chart_driver_wording import _revise_page
    from adaptive_document_agent.agent.retained_page_sources import RetainedPage
    result, _, _ = fixture(2)
    p = result.document.pages[0]
    p.text = 'The original record explains the timing of the change.'
    page = RetainedPage(title='Timing', message='Assess operational timing.', source_context=[dict(
        scope='Timing', description='Explains the timing of the change.', quote=dict(page=p.page_number,text=p.text))])
    class Mock:
        def generate_structured(self,messages,schema,**kwargs):
            return schema(edits=[],supplement=dict(driver_index=0, description='Attributes the change to timing.',
                                                    passages=['not_in_the_new_sources']))
    with pytest.raises(ValueError, match='located original passages'):
        _revise_page(Mock(),result,page,'See source page 1.',{},review_pages=[p.page_number])
