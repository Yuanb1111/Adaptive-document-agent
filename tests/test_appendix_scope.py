import pytest

from adaptive_document_agent.agent.appendix_scope import list_continuations
from adaptive_document_agent.agent.source_appendix_review import AppendixDispositions, _fit_conclusions


@pytest.mark.parametrize('marker,first,supported', [('v', 4, True), ('3', 4, True),
                                                     ('i', 4, False), ('4', 3, False)])
def test_only_the_selected_section_opening_can_supply_a_continuation(marker, first, supported):
    checks = [dict(section_id='s', section_extent=[3, 8], pages=[first, 5])]
    passages = {'a': dict(page=first, start=0, text=f'Technical work\n({marker}) Pilot testing.'),
                'b': dict(page=5, start=0, text='(v) Later item.')}
    found = list_continuations(checks, passages)
    assert bool(found) == supported
    if found:
        assert found['s'][0] == 'a'


@pytest.mark.parametrize('note', ['', 'The selected passages provide only part of the breakdown.'])
def test_model_can_add_a_scope_limit_without_rewriting_amounts_or_other_findings(note):
    passages = {'p': dict(page=5, start=0, text='Projects\n(iii) Approximately 13.8% for exploration.')}
    checks = [dict(section_id='s', pages=[5], section_extent=[4, 5])]
    wording = 'Approximately 13.8% will fund exploration. ' * 8 + 'The estimate depends on costs. ' * 8
    proposal = AppendixDispositions(sections=[dict(section_id='s', disposition='include',
        reason='Explain the funding.', references=['p'], conclusions=[dict(label='Projects',
        text=wording.strip(), references=['p'])])])
    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            assert set(schema.model_fields) == {'s0_i0_scope'}
            assert 'opening_marker' in messages[-1]['content'] and '(iii)' in messages[-1]['content']
            return schema(s0_i0_scope=[note])
    _fit_conclusions(Client(), proposal, passages, {}, checks=checks)
    item, = proposal.sections[0].conclusions
    assert ' '.join([item.text, item.source_detail]) == ' '.join(filter(None, [wording.strip(), note]))
    assert item.references == ['p']
