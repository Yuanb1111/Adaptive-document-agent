"""Pure checks on measured copy fields. No model responses or network."""
from types import SimpleNamespace

from pydantic import ValidationError
import pytest

from adaptive_document_agent.agent.compact_summary import SummarySynthesisDraft
from adaptive_document_agent.agent.summary_fit_copy import apply_fit, fit_fields, fit_schema


def example():
    paragraph = 'The result remains sensitive to demand and distribution costs. ' * 5
    pages = [dict(title='Topic', placement='body', items=[dict(
        label='Economics', text=paragraph, fact_ids=[f'f{i}'], meaning_refs=[
            dict(part_id=f'part-{i}', meaning_index=0, summary_quote=paragraph)])]) for i in range(2)]
    draft = SummarySynthesisDraft(pages=pages)
    feedback = dict(groups=[dict(current_physical_slides=i+1, one_slot_capacity_inches=4.0,
                                 unpaginated_full_width_load_inches=5) for i in range(2)],
                    meaning_inventory=[dict(part_id=f'part-{i}', meaning_index=0, meaning=f'claim{i}')
                                       for i in range(2)])
    catalog = {f'f{i}': (None, None, SimpleNamespace(source_quote=f'evidence{i}')) for i in range(2)}
    return draft, fit_fields(draft, feedback, 2, catalog)


def test_only_spilling_copy_can_change_and_retains_its_exact_addresses():
    original, fields = example()
    assert list(fields) == ['group_2_paragraph_1']
    key, = fields
    assert fields[key]['meanings'] == ['claim1'] and fields[key]['quotes'] == ['evidence1']
    assert fit_schema(fields).wire_schema()['required'] == [key]
    edit = 'Demand and distribution costs affect results.'
    result = apply_fit(original, fields, {key: edit})
    assert result.pages[0] == original.pages[0] and result.pages[1] != original.pages[1]
    item = result.pages[1].items[0]
    assert item.fact_ids == ['f1'] and item.text == edit
    assert item.meaning_refs[0].part_id == 'part-1' and item.meaning_refs[0].summary_quote == edit
    assert original.pages[1].items[0].text != edit
    assert apply_fit(original, fields, {key: None}) == original


def test_fit_rejects_overflow_new_addresses_blank_copy_and_stale_measurement():
    draft, fields = example()
    key, = fields
    for invalid in ({}, {key: 'x' * (fields[key]['limit']+1)}, {key: None, 'new': 'untrusted'}):
        with pytest.raises(ValidationError):
            apply_fit(draft, fields, invalid)
    with pytest.raises(ValueError, match='empty'):
        apply_fit(draft, fields, {key:'   '})
    draft.pages[1].items[0].text += 'Different version'
    with pytest.raises(ValueError, match='changed'):
        apply_fit(draft, fields, {key:'New copy'})
