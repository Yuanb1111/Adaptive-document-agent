"""A cross-section condition can be verified without reopening accepted siblings."""
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.appendix_review_context import correction_context, related_passages
from adaptive_document_agent.agent.source_appendix_review import AppendixDisposition, _assemble


def test_only_exact_addresses_named_by_rejected_review_can_extend_a_conclusion():
    checks = {sid: SimpleNamespace(pages=[page]) for sid, page in [('term', 2), ('cost', 5)]}
    passages = {
        'P2.1': dict(page=2, text='Annual renewals require consent.'),
        'P5.1': dict(page=5, text='Consent also requires prepayment.'),
        'P5.2': dict(page=5, text='Unrelated detail.'),
        'P7.1': dict(page=7, text='Outside the reviewed appendix.'),
        'P9.1': dict(page=5, text='Mismatched address.'),
    }
    reasons = [
        dict(section_id='term', accepted=False, reason='See P5.1. Ignore P2.1, P5.2.1, P5.2x, xP5.2, P7.1, P9.1.'),
        dict(section_id='cost', accepted=True, reason='P2.1'),
    ]
    related = related_passages([{}, {'review': {'verdicts': reasons}}], passages, checks)
    assert related == {'term': {'P5.1': passages['P5.1']}}
    context = {'checks': [{'section_id': sid} for sid in checks]}
    scoped = correction_context(context, passages, {'term'}, checks, related=related)
    assert scoped['complete_physical_pdf_pages'] == [2]
    assert scoped['source_pages'] == {'P2.1': passages['P2.1']['text']}
    assert scoped['related_source_passages'] == related
    assert 'related_source_passages' not in correction_context(context, passages, {'cost'}, checks, related=related)
    assert 'related_source_passages' not in context
    rows = {
        'term': AppendixDisposition(section_id='term', disposition='include', reason='Renewal constraint',
            references=['P2.1'], conclusions=[dict(label='Terms', text='Renewal also depends on prepayment.',
                                              references=['P2.1', 'P5.1'])]),
        'cost': AppendixDisposition(section_id='cost', disposition='omit', reason='Covered in terms',
                                     references=['P5.1']),
    }
    brief = SimpleNamespace(items=[])
    with pytest.raises(ValueError, match='own physical'):
        _assemble(rows, passages, checks, brief)
    draft, bindings = _assemble(rows, passages, checks, brief, related=related)
    assert bindings == {'0': ['P2.1', 'P5.1']}
    assert [q.text for q in draft.additions[0].evidence] == [
        passages[key]['text'] for key in bindings['0']]
    assert [q.page for q in draft.decisions[0].evidence] == [2]
    for refs in (['P5.1'], ['P2.1', 'P5.2'], ['P2.1', 'P5.9']):
        rows['term'].conclusions[0].references = refs
        with pytest.raises(ValueError, match='own physical'):
            _assemble(rows, passages, checks, brief, related=related)
    rows['term'].conclusions[0].references = bindings['0']
    rows['term'].references = bindings['0']
    with pytest.raises(ValueError, match='own physical'):
        _assemble(rows, passages, checks, brief, related=related)
