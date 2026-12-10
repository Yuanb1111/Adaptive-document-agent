from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.summary_authored_coverage import restore_layout_addresses


@pytest.mark.parametrize('case', ['unique', 'ambiguous', 'different_facts', 'wrong_index', 'uncited'])
def test_layout_address_needs_exact_earlier_assignment_and_current_owner(case):
    owner = 'summary_part_0123456789abcdef'
    typo = 'summary_part_00123456789abcdef'
    other = 'summary_part_00123456789abcde' if case == 'ambiguous' else 'summary_part_aaaaaaaaaaaaaaaa'
    catalog = {key:(SimpleNamespace(id=value),) for key, value in [('f0',owner),('f1',other)]}

    def draft(facts, refs):
        item = SimpleNamespace(fact_ids=facts, meaning_refs=[SimpleNamespace(part_id=p, meaning_index=i) for p,i in refs])
        return SimpleNamespace(pages=[SimpleNamespace(items=[item])])

    original = draft(['f0','f1'] if case=='different_facts' else ['f0'], [(owner,0),(owner,1)])
    current = draft(['f0'], ([(owner,0)] if case!='uncited' else []) + [(typo,2 if case=='wrong_index' else 1)])
    record = {}
    restore_layout_addresses(current,original,catalog,record)
    assert current.pages[0].items[0].meaning_refs[-1].part_id == (owner if case=='unique' else typo)
    assert bool(record) == (case=='unique')
