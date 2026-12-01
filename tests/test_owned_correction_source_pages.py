import pytest
import json

from adaptive_document_agent.agent.retained_page_revision import _owned_correction_source_pages


@pytest.mark.parametrize('reason,cited_pages', [
    ('Source p. 30: preserve the complete material qualification.', {30}),
    ('Source pp. 30–32: retain each period-specific driver.', {30, 31, 32}),
])
def test_explicit_physical_citations_keep_anchor_and_adjacent_source_pages(reason,cited_pages):
    available_pages=set(range(1,41))
    anchors={10}
    expected=({page for anchor in anchors for page in range(anchor-2,anchor+3)}
              | {page for cited in cited_pages for page in range(cited-2,cited+3)})

    selected=_owned_correction_source_pages([reason],anchors,available_pages)

    assert set(selected)==expected


@pytest.mark.parametrize('reason', [
    'The source supports retaining the omitted qualification.',
    'Source p. 99: this page is not available in the supplied source.',
    'The printed folio is 30, but no physical source page is identified.',
    'Check pp. 19, 35 for the conditions.',
    'Compare pp. 19–21 and 35.',
    'On pp. 19/35 verify both exceptions.',
])
def test_nonlocatable_or_invalid_reviewer_note_falls_back_to_all_available_pages(reason):
    available_pages={4,5,6,19,20,21,22,35}

    selected=_owned_correction_source_pages([reason],{20},available_pages)

    assert set(selected)==available_pages


@pytest.mark.parametrize('earlier_located', [True, False])
def test_second_writer_keeps_original_and_changed_proofs_and_all_located_objections(earlier_located):
    from adaptive_document_agent.agent.retained_page_revision import revise_retained_pages
    from adaptive_document_agent.agent.retained_page_sources import source_row_assurance, writer_context
    from adaptive_document_agent.models import DocumentPage
    from adaptive_document_agent.models.executive_brief import BriefQuote
    from adaptive_document_agent.utils.record_encoding import decode_records
    from tests.test_retained_analysis_v216 import gateway
    from tests.test_retained_source_citations import fixture

    result, context, selection = fixture()
    iid = selection.ordered_insight_ids[0]
    for number in range(230, 256):
        if number != 234:
            result.document.pages.append(DocumentPage(page_number=number, text=f'Original physical source for page {number}.'))
    pages = {p.page_number: p.text for p in result.document.pages}
    packet, aliases = writer_context(context)
    packet['source_pages'] = [dict(page=n, text=t) for n, t in sorted(pages.items())]
    packet['source_row_assurance'] = source_row_assurance(result, aliases)
    selection.decisions[0].page.context_evidence = [BriefQuote(page=244, text=pages[244])]
    first = dict(edits={iid: dict(context_evidence=[dict(page=239, text='Incorrect quotation content.')] )})
    second = dict(edits={iid: dict(context_evidence=[dict(page=239, text=pages[239])])})
    llm = gateway([first, second])
    earlier = 'Verify the historical qualification on page 250.' if earlier_located else 'Verify the historical qualification.'
    revised = revise_retained_pages(llm, result, packet, aliases, selection.model_dump(),
        {iid:['Verify the reported qualification on page 234.']}, earlier_issues={iid:[earlier]})
    assert revised[iid].context_evidence == [BriefQuote(page=239, text=pages[239])]
    submitted = [decode_records(json.loads(c[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0]))
                 for c in llm.client.calls]
    first_pages, second_pages = [{p['page']:p['text'] for p in req['source_pages']} for req in submitted]
    assert first_pages == pages
    expected = {n for anchor in (234, 239, 244, 250) for n in range(anchor-2, anchor+3)}
    assert second_pages == ({n: pages[n] for n in expected} if earlier_located else pages)
