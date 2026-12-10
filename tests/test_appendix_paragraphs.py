import pytest

from adaptive_document_agent.agent.appendix_paragraphs import split_reviewed_body
from adaptive_document_agent.agent.source_appendix_review import AppendixDispositions, _assemble, _fit_conclusions
from adaptive_document_agent.agent.source_integration_review import _validate
from adaptive_document_agent.models.executive_brief import ExecutiveBriefItem
from adaptive_document_agent.services.executive_brief import brief_items
from tests.test_source_integration_v166 import fixture


@pytest.mark.parametrize(('slots', 'borrow_number', 'expected'), [(1, False, True), (0, False, False), (1, True, False)])
def test_pairing_preserves_each_heading_and_its_own_numeric_evidence(slots, borrow_number, expected):
    from adaptive_document_agent.agent.appendix_paragraphs import fit_section_paragraphs
    from adaptive_document_agent.models.coverage import SectionCoverage
    result, _ = fixture()
    coverage = result.profile.source_coverage
    check, = coverage.checks
    coverage.sections.append(SectionCoverage(id=check.section_id, title='Supply terms', start_page=12, end_page=12))
    values = ['Customers may cancel orders.', 'Delivery requires 18 days.']
    next(p for p in result.document.pages if p.page_number == 12).text = '\n'.join(values)
    passages = {k:dict(page=12,text=value) for k,value in zip(('a','b'), values)}
    row, = AppendixDispositions(sections=[dict(section_id=check.section_id, disposition='include',
        reason='Terms affect commitments.', references=['a','b'], conclusions=[
            dict(label='Cancellation', text='Customers may cancel in 18 days.' if borrow_number else values[0], references=['a']),
            dict(label='Delivery', text=values[1], references=['b'])])]).sections
    before = row.model_copy(deep=True)
    audit = {}
    assert fit_section_paragraphs({check.section_id:row},coverage.checks_by_review_id(),passages,result,slots,audit) is expected
    if not expected:
        assert row == before and not audit
        return
    combined, = row.conclusions
    assert (combined.label,combined.text,combined.source_detail) == (
        'Supply terms', 'Cancellation — ' + values[0], 'Delivery — ' + values[1])
    assert combined.references == ['a','b'] and row.references == before.references


@pytest.mark.parametrize('ending', ['. ', '。'])
def test_split_preserves_complete_source_copy(ending):
    left, right = 'A' * 300 + ending.rstrip(), 'B' * 310
    assert split_reviewed_body('A' * 300 + ending + right) == (left, right)
    assert split_reviewed_body('A' * 568) is None
    assert split_reviewed_body('A' * 540 + ' Mr. ' + 'B' * 200) is None


def test_second_paragraph_is_rendered_validated_and_round_trips():
    result, source = fixture()
    brief = result.executive_brief
    check, = result.profile.source_coverage.checks
    paragraphs = ['A condition matters. ' * 14, 'A qualification also applies. ' * 12]
    text = ''.join(paragraphs).strip()
    sections = AppendixDispositions(sections=[dict(section_id=check.section_id, disposition='include',
        reason='The conditions affect timing.', references=['p'], conclusions=[
            dict(label='Terms', text=text, references=['p'])])])
    passages = {'p':dict(page=12, text=source)}
    log = {}
    _fit_conclusions(None, sections, passages, log, reviewed_sections={check.section_id})
    assert log['visible_continuations'] == ['s0_i0']
    draft, _ = _assemble({check.section_id:sections.sections[0]}, passages, {check.section_id:check}, brief)
    result.executive_brief = _validate(draft, result, brief, {check.section_id:check})
    actual = result.executive_brief.items[-1]
    assert actual.source_detail and ExecutiveBriefItem.model_validate_json(actual.model_dump_json()) == actual
    assert 'source_detail' not in ExecutiveBriefItem.model_json_schema()['properties']
    assert ' '.join(brief_items(result)[-1].text.split()) == text
    draft.additions[-1].source_detail = 'Unsubstantiated amount of 847291 units.'
    with pytest.raises(ValueError, match='unsupported numeric'):
        _validate(draft, result, brief, {check.section_id:check})
