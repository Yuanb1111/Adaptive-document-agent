import json

import pytest

from adaptive_document_agent.agent.introduction_basis_clarification import clarify_basis


@pytest.mark.parametrize('phrase,main,valid', [
    ('registered participants', 'The survey reports a share of 8%', True),
    ('registered households', 'The survey reports a share of 8%', False),
    ('registered participants', 'The share is 8% of registered participants', False),
])
def test_basis_edit_is_scoped_and_requires_literal_evidence(phrase, main, valid):
    source = dict(parts=[dict(id='p', source_text='The share was 8%, in terms of registered participants.'),
                         dict(id='q', source_text='Information from another source.')])
    finding = dict(part_id='p', meaning_id='p:meaning-2', finding_id='finding-0',
                   current_meaning='The share was 8% of participants.', reason='Basis is ambiguous.')
    note = 'The survey mentions registered participants without defining the denominator.'
    record = {}

    class Mock:
        def generate_structured(self, messages, schema, **kwargs):
            body = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            assert body['source'] == source['parts'][0] and body['same_part_meanings'] == ['Current assertion.']
            assert not kwargs['allow_repair']
            return schema(reported_assertion=main, basis_phrase=phrase, qualification=note)

    def run():
        return clarify_basis(Mock(), source, finding, [dict(part_id='p', meaning='Current assertion.'),
                             dict(part_id='q', meaning='Other assertion.')], record, None)

    if valid:
        proposal = run()
        assert len(proposal.edits) == 1 and proposal.edits[0].meaning_id == finding['meaning_id']
        assert proposal.edits[0].required_meanings[0].meaning == main + '. ' + note
        assert proposal.finding_dispositions[0].referenced_meaning_ids == [finding['meaning_id']]
        assert phrase in proposal.finding_dispositions[0].reason and note in proposal.finding_dispositions[0].reason
    else:
        with pytest.raises(ValueError, match='literal source phrase'):
            run()
    assert record['basis_clarification']['basis_phrase'] == phrase


@pytest.mark.parametrize('fault', ['valid', 'duplicate address', 'different source', 'other issue', 'untyped', 'two bases'])
def test_shared_basis_requires_distinct_bound_unsupported_assertions(fault):
    from adaptive_document_agent.agent.introduction_basis_clarification import shared_basis_findings
    a = dict(kind='meaning', issue_type='unsupported_assertion', part_id='p', meaning_id='p:meaning-1')
    b = {**a, 'meaning_id':'p:meaning-2', 'uncertain_basis':True}
    if fault=='duplicate address': b['meaning_id']=a['meaning_id']
    if fault=='different source': b['part_id']='q'
    if fault=='other issue': a['issue_type']='new_assertion'
    if fault=='untyped': b.pop('uncertain_basis')
    if fault=='two bases': a['uncertain_basis']=True
    assert shared_basis_findings([a,b]) == (fault=='valid')


def test_material_uncertainty_keeps_the_specific_measure_out_of_the_factual_clause():
    from adaptive_document_agent.agent.introduction_basis_clarification import (
        IntroductionBasisClarification, _join_clarification)
    part = dict(source_text='The panel reports second place and 6%, by weight of recovered paper.')
    phrase = 'by weight of recovered paper'
    assertion = 'The panel reports second place and a 6% share.'
    raw = IntroductionBasisClarification(reported_assertion=assertion, basis_phrase=phrase,
        qualification='The panel leaves the scope of the weight basis unclear.')
    with pytest.raises(ValueError, match='complete disputed source phrase'):
        _join_clarification(raw, part)
    note = f'The scope of “{phrase}” is unclear for the rank and share.'
    raw = raw.model_copy(update={'qualification':note})
    assert _join_clarification(raw, part) == assertion + ' ' + note
    with pytest.raises(ValueError, match='separate from the reported assertion'):
        _join_clarification(raw.model_copy(update={'reported_assertion':assertion[:-1] + ', ' + phrase}), part)


def test_locate_only_a_unique_reviewed_clause_on_an_existing_assertion():
    from adaptive_document_agent.agent.introduction_meaning_resolution import _quoted_trailing_clause
    finding = dict(kind='meaning', issue_type='unsupported_assertion', meaning_id='p:meaning-1',
        current_meaning='The survey ranks the group first; the editor cannot establish the basis.',
        reason='Remove the description “the editor cannot establish”.')
    assert _quoted_trailing_clause([finding]) == dict(meaning_id='p:meaning-1',
        preceding_clause='The survey ranks the group first', disputed_clause='the editor cannot establish the basis.')
    assert not _quoted_trailing_clause([{**finding, 'reason':'Reassess “the group” and “the editor”.'}])
    assert not _quoted_trailing_clause([{**finding, 'issue_type':'missing_qualification'}])
    assert not _quoted_trailing_clause([finding, finding])


def test_direct_attribution_preserves_disputed_source_syntax_without_editorial_copy():
    from adaptive_document_agent.agent.introduction_basis_clarification import (
        IntroductionBasisClarification, _join_clarification)
    part = dict(source_text='The panel writes: We ranked second with a share of 6% by weight of\nrecovered paper.')
    sentence = 'We ranked second with a share of 6% by weight of recovered paper.'
    raw = IntroductionBasisClarification(basis_handling='quote_source_assertion', basis_phrase='by weight of recovered paper',
        reported_assertion='The panel writes,', source_assertion_quote=sentence)
    assert _join_clarification(raw, part) == f'The panel writes, “{sentence}”'
    for change in ({'source_assertion_quote':sentence.replace('6%', '8%')},
                   {'source_assertion_quote':raw.basis_phrase}, {'qualification':'A separate interpretation.'}):
        with pytest.raises(ValueError, match='continuous source assertion'):
            _join_clarification(raw.model_copy(update=change), part)


@pytest.mark.parametrize('reason,note,valid', [
    ('There is no further unambiguous relationship to state.', '', True),
    ('', '', False),
    ('A reason.', 'The source uses the wording above.', False),
])
def test_unassigned_phrase_can_stay_in_evidence_only_with_explicit_disposition(reason,note,valid):
    from adaptive_document_agent.agent.introduction_basis_clarification import IntroductionBasisClarification, _join_clarification
    part = dict(source_text='The survey reports 8%, in terms of registered participants.')
    main = 'The survey reports an 8% share.'
    raw = IntroductionBasisClarification(reported_assertion=main, basis_phrase='registered participants',
        basis_handling='keep_phrase_in_evidence', qualification=note, omission_reason=reason)
    if valid:
        assert _join_clarification(raw,part)==main
    else:
        with pytest.raises(ValueError,match='audit reason'):
            _join_clarification(raw,part)


def test_split_edit_preserves_writer_evidence_decision_for_the_independent_reviewer():
    from adaptive_document_agent.agent.introduction_basis_clarification import clarify_split_basis
    from adaptive_document_agent.agent.source_qualifier_scope import SOURCE_QUALIFIER_SCOPE_RULES
    source = dict(parts=[dict(id='p', source_text='The survey reports first place and a 9% share by volume.')])
    def finding(n, text):
        return dict(part_id='p',meaning_id=f'p:meaning-{n}',finding_id=f'finding-{n}',
                    current_meaning=text,reason='Check the basis.',uncertain_basis=n==2)
    findings=[finding(1,'First place by value.'),finding(2,'A volume share of 9%.')]
    why='The source does not separately identify a volume denominator for that share.'
    class Writer:
        def generate_structured(self, messages, schema, **kwargs):
            assert SOURCE_QUALIFIER_SCOPE_RULES in messages[0]['content']
            return schema(assertion_1='The survey ranks the group first.',assertion_2=dict(
                reported_assertion='The survey reports a 9% share.',basis_phrase='by volume',
                basis_handling='keep_phrase_in_evidence',omission_reason=why))
    proposal=clarify_split_basis(Writer(), source, findings, [], {}, None)
    ranking,share=proposal.finding_dispositions
    assert ranking.finding_id=='finding-1' and why not in ranking.reason
    assert share.finding_id=='finding-2' and share.referenced_meaning_ids==['p:meaning-2']
    assert all(term in share.reason for term in ('by volume','keep_phrase_in_evidence',why))
    assert why not in proposal.edits[1].required_meanings[0].meaning
