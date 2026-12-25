import io
import json

import pytest
from pptx import Presentation


def test_source_review_references_only_identical_evidence_and_keeps_current_qualifiers_visible():
    from adaptive_document_agent.agent.source_appendix_review import _appendix_review_copy
    from adaptive_document_agent.models.executive_brief import ExecutiveBrief, ExecutiveBriefItem
    quote = dict(page=2, text='As of the survey date, no orders had been placed.')
    item = ExecutiveBriefItem(label='Orders', text=quote['text'], evidence=[quote])
    base = ExecutiveBrief(items=[item])
    merged = ExecutiveBrief(items=[item, item.model_copy(update={'label':'Status'})])
    context = {'current_brief':base.model_dump()}
    passages = {'p':quote, 'q':{**quote, 'page':3}}
    wire, current = _appendix_review_copy(context, merged, {'0':['q'], '1':['p']}, passages)
    assert wire == {'original_body_item_indexes':[0]} and context['current_brief'] == base.model_dump()
    assert current['items'][0] == merged.items[0].model_dump()
    assert current['items'][1]['text'] == quote['text'] and current['items'][1]['evidence_passage_ids'] == ['p']
    assert 'evidence' not in current['items'][1] and merged.items[1].evidence[0].page == 2

from adaptive_document_agent.agent.retained_analysis import SELECTION_CODE
from adaptive_document_agent.agent.source_integration_review import review_supplementary_sources, resolved_source_check_ids
from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.services.presentation_source_appendix import render_source_appendix, verify_exported_appendix
from adaptive_document_agent.services.source_appendix import source_passages
from tests.test_source_integration_v166 import fixture


def test_fitting_an_overlong_field_preserves_other_fields_and_never_slices_authored_copy():
    from adaptive_document_agent.agent.source_appendix_review import AppendixDispositions, _fit_conclusions
    long_text = 'An unchanged source-supported condition. ' * 20
    proposal = AppendixDispositions(sections=[dict(section_id='scope', disposition='include',
        reason='Preserve conditions.', references=['P1.1'], conclusions=[
            dict(label='A long descriptive heading ' * 3, text=long_text, references=['P1.1']),
            dict(label='Other finding', text='Other supported text.', references=['P1.1'])])])
    original = proposal.model_copy(deep=True)
    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == 'AppendixFieldAlternatives':
                return schema(s0_i0=[long_text], s0_i0_heading=['An even longer heading. ' * 5, 'Service conditions'])
            assert set(schema.model_fields) == {'s0_i0'}
            return schema(s0_i0=['The service depends on staff training.'])
    _fit_conclusions(Client(), proposal, {'P1.1': {'text': 'The service depends on staff training.'}}, {})
    actual, other = proposal.sections[0].conclusions
    assert actual.label == 'Service conditions' and actual.text == 'The service depends on staff training.'
    assert actual.references == original.sections[0].conclusions[0].references
    assert other == original.sections[0].conclusions[1]


@pytest.mark.parametrize('mode', ['alternate', 'retry', 'rejected'])
def test_compression_never_transfers_printed_or_other_conclusion_page_numbers(mode):
    from adaptive_document_agent.agent.source_appendix_review import AppendixDispositions, _fit_conclusions
    from adaptive_document_agent.agent.appendix_conclusion_numbers import conclusion_number_error
    proposal = AppendixDispositions(sections=[dict(section_id='scope', disposition='include',
        reason='Separate service conditions.', references=['P12.1', 'P13.1'], conclusions=[
            dict(label='Conditions', text='Staff training is required. ' * 32, references=['P12.1']),
            dict(label='Demand', text='Cancellation rights affect demand.', references=['P13.1'])])])
    passages = {'P12.1': dict(page=12, text='Staff training is required.\n– 7 –'),
                'P13.1': dict(page=13, text='Cancellation rights affect demand.')}
    audit = {}
    body = 'Staff training is required.'
    bad = [body + ' See p.7.', body + ' See pp. 12–13.']
    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            if mode == 'alternate':
                return schema(s0_i0=[*bad, body])
            if schema.__name__ == 'ShorterAppendixFields' and mode == 'retry':
                return schema(s0_i0=[body])
            return schema(s0_i0=bad)
    if mode == 'rejected':
        with pytest.raises(ValueError, match='page citation outside'):
            _fit_conclusions(Client(), proposal, passages, audit)
    else:
        _fit_conclusions(Client(), proposal, passages, audit)
        assert proposal.sections[0].conclusions[0].text == body
    assert len(audit['field_candidates']) == (1 if mode == 'alternate' else 2)
    first = audit['field_candidates'][0]['s0_i0']
    assert first['bound_pdf_pages'] == [12]
    assert all(conclusion_number_error('Conditions: ' + row[0]) for row in first['citation_errors'][:2])
    assert proposal.sections[0].conclusions[0].references == ['P12.1']
    assert proposal.sections[0].conclusions[1].text == 'Cancellation rights affect demand.'


@pytest.mark.parametrize('change,eligible', [
    ('new_feedback_and_body',True), ('same_body',False), ('other_section',False), ('same_feedback',False)])
def test_final_appendix_correction_requires_new_objection_and_progress_in_its_own_body(change,eligible):
    from adaptive_document_agent.agent.source_appendix_review import _new_section_objection
    def entry(version, text):
        return dict(review={'verdicts':[dict(section_id='a', accepted=False, reason='Check '+version)]},
            draft=dict(decisions=[dict(section_id='a',brief_item_indexes=[0,2]),
                                  dict(section_id='b',brief_item_indexes=[3])],
                       additions=[dict(text=text),dict(text='Other section '+version)]))
    previous = [entry('1','Prior wording'),entry('2','Revised wording')]
    current = entry('3','Final wording')
    if change == 'same_body':
        current = entry('2','Revised wording')
    if change == 'other_section':
        current = entry('3','Prior wording')
    feedback = {'a':'Check 2' if change == 'same_feedback' else 'Check 3'}
    assert _new_section_objection([*previous,current], feedback, 2) is eligible


@pytest.mark.parametrize("targeted", [False, True])
def test_remaining_appendix_slots_and_objections_survive_invalid_scoped_patch(targeted):
    result, condition = fixture()
    result.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, severity='info', stage='report',
        message=json.dumps({'chart_interpretation': True})))
    checks = result.profile.source_coverage.checks
    checks.append(checks[0].model_copy(update={'section_id': 'additional'}))
    writes, reviews = [], []

    class Client:
        routes_targeted_reviews = targeted

        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            if schema.__name__ in ('AppendixDispositions', 'DisputedAppendixFindings'):
                assert (schema.__name__ == "DisputedAppendixFindings") == (targeted and bool(writes))
                writes.append(packet)
                if len(writes) == 1:
                    return schema(sections=[dict(section_id=sid, disposition='include', references=['P12.1'],
                        reason='The cancellation right affects purchases.', conclusions=[dict(label='Contract terms',
                        text=condition, references=['P12.1'])] if sid == 'contracts' else [dict(label='Purchases',
                        text='Customers may cancel purchases.', references=['P12.1'])]) for sid in packet['requested']])
                assert packet['requested'] == ['additional'] and packet['context']['available_new_items'] == 3
                assert packet['feedback'] == {'additional': 'Assess the effect on demand.'}
                assert set(packet['previous']) == {"additional"}
                assert [r['section_id'] for r in packet['context']['checks']] == ["additional"]
                row = packet['previous']['additional']
                if len(writes) == 2:
                    row['conclusions'] *= 4
                else:
                    assert packet['protocol_error'] and len(row['conclusions']) == 1
                    row['conclusions'][0]['text'] = 'Cancellation rights limit the certainty of future demand.'
                return schema(sections=[row])
            reviews.append(packet)
            assert {r['section_id'] for r in packet['context']['checks']} == {"contracts", "additional"}
            assert packet['visible_appendix_passages'] == list(packet['context']['source_pages'])
            return schema(verdicts=[dict(section_id=row['section_id'],
                accepted=row['section_id']=='contracts' or len(reviews)>1, reason='Assess the effect on demand.')
                for row in packet['decisions']])

    merged = review_supplementary_sources(Client(), result, result.executive_brief)
    assert resolved_source_check_ids(result, merged) == {'additional', 'contracts'}
    assert len(writes) == 3 and len(reviews) == 2


@pytest.mark.parametrize('accept_correction', [True, False])
def test_last_protocol_attempt_can_receive_one_source_review_correction(accept_correction):
    result, condition = fixture()
    result.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, severity='info', stage='report',
        message=json.dumps({'chart_interpretation': True})))
    writes, reviews = [], []

    class Client:
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            if schema.__name__ == 'AppendixDispositions':
                writes.append(packet)
                if len(writes) <= 2:
                    return schema(sections=[])
                return schema(sections=[dict(section_id='contracts', disposition='include',
                    reason='Early termination affects demand certainty.', references=['P12.1'],
                    conclusions=[dict(label='Contract risk', text=condition, references=['P12.1'])])])
            reviews.append(packet)
            return schema(verdicts=[dict(section_id='contracts', accepted=accept_correction and len(reviews)==2,
                reason='Preserve the exact termination condition.')])

    updated = review_supplementary_sources(Client(), result, result.executive_brief)
    assert len(writes) == 4 and len(reviews) == 2
    assert writes[-1]['feedback'] == {'contracts': 'Preserve the exact termination condition.'}
    assert bool(resolved_source_check_ids(result, updated)) == accept_correction
    if not accept_correction:
        class ResumeClient(Client):
            def generate_structured(self, messages, schema, **kwargs):
                if schema.__name__ == 'AppendixDispositions':
                    packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
                    assert packet['previous']['contracts']['conclusions'][0]['text'] == condition
                    assert packet['requested'] == ['contracts'] and packet['feedback']
                    return schema(sections=[packet['previous']['contracts']])
                return schema(verdicts=[dict(section_id='contracts', accepted=True, reason='Fresh source review.')])
        retried = result.model_copy(deep=True)
        updated = review_supplementary_sources(ResumeClient(), retried, result.executive_brief, previous=result)
        assert resolved_source_check_ids(retried, updated) == {'contracts'}


def test_checked_appendix_preserves_source_and_native_links_after_serialization():
    from adaptive_document_agent.services.pptx_export import _resolve_template_path
    from adaptive_document_agent.services.presentation_summary import render_complete_summary
    from adaptive_document_agent.services.executive_brief import brief_items

    result, condition = fixture()
    result.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, severity='info', stage='report',
        message=json.dumps({'chart_interpretation': True})))
    page = next(p for p in result.document.pages if p.page_number == 12)
    page.text += '\n\n' + ('The notice specifies further requirements. ' * 30) + ' from'
    source = source_passages(result)
    assert ''.join(v['text'] for v in source.values()) == page.text

    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == 'AppendixDispositions':
                return schema(sections=[dict(section_id='contracts', disposition='include',
                    reason='Early termination affects demand certainty.', references=['P12.1'],
                    conclusions=[dict(label='Contract risk', text=condition, references=['P12.1'])])])
            return schema(verdicts=[dict(section_id='contracts', accepted=True, reason='Condition is included.')])

    result.executive_brief = review_supplementary_sources(Gateway(), result, result.executive_brief)
    assert resolved_source_check_ids(result, result.executive_brief) == {'contracts'}
    deck = Presentation(_resolve_template_path())
    render_complete_summary(deck, 'Conclusion', brief_items(result))
    render_source_appendix(deck, result)
    from adaptive_document_agent.services.ppt_preflight import PresentationPreflight
    PresentationPreflight(deck).validate_and_sanitize()
    stream = io.BytesIO()
    deck.save(stream)
    verify_exported_appendix(stream.getvalue(), result)
    reopened = Presentation(io.BytesIO(stream.getvalue()))
    first = next(s for slide in reopened.slides for s in slide.shapes if s.name == 'source-verbatim:P12.1')
    first.text = 'Changed passage.'
    stream = io.BytesIO()
    reopened.save(stream)
    with pytest.raises(ValueError, match='complete original'):
        verify_exported_appendix(stream.getvalue(), result)
    audit = json.loads(result.validation_warnings[-1].message)
    audit['appendix']['bindings']['1'] = ['P12.2']
    result.validation_warnings[-1].message = json.dumps(audit)
    assert not resolved_source_check_ids(result, result.executive_brief)


def test_rejected_aggregate_is_rewritten_only_against_its_own_evidence():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.source_appendix_review import AppendixDisposition
    from adaptive_document_agent.agent.appendix_conclusion_numbers import repair_conclusion_numbers
    result, _ = fixture()
    proof = 'The plan allocates 30% to equipment and 10% to buildings.'
    result.document.pages[0].text = proof
    passages = {'p': {'page': 1, 'text': proof}}
    section = AppendixDisposition(section_id='plan', disposition='include', reason='Assess the uses.',
        references=['p'], conclusions=[dict(label='Capital expenditure',
            text='Equipment and buildings represent 40% of the plan.', references=['p'])])
    def generate(messages, schema, **kwargs):
        return schema(conclusion_1=['These allocations leave 60% for other uses.', proof])
    assert repair_conclusion_numbers(SimpleNamespace(generate_structured=generate), result,
                                     {'plan': section}, passages, {})
    assert section.conclusions[0].text == proof
    assert section.conclusions[0].references == ['p']


@pytest.mark.parametrize("supported", [False, True])
def test_source_bound_edit_can_fit_two_sentences_only_if_both_validate(supported):
    from types import SimpleNamespace
    from adaptive_document_agent.agent.source_appendix_review import AppendixDisposition
    from adaptive_document_agent.agent.appendix_conclusion_numbers import repair_conclusion_numbers
    result, _ = fixture()
    proof = "The plan allocates 30% to equipment and 10% to buildings."
    result.document.pages[0].text = proof
    bad = "Equipment represents 40% of the plan."
    opening = "Equipment accounts for 30% " + "under the agreed plan " * 13 + "for construction."
    ending = ("Buildings account for " + ("10%" if supported else "70%")
              + " under " + "the staged implementation of " * 10 + "the project.")
    section = AppendixDisposition(section_id="plan", disposition="include", reason="Assess the uses.",
        references=["p"], conclusions=[dict(label="Allocation", text=bad, references=["p"])])
    def generate(messages, schema, **kwargs):
        return schema(conclusion_1=[opening + " " + ending])
    audit = {}
    ok = repair_conclusion_numbers(SimpleNamespace(generate_structured=generate), result,
        {"plan": section}, {"p": {"page": 1, "text": proof}}, audit)
    assert ok is supported
    claim = section.conclusions[0]
    assert (claim.text, claim.source_detail) == ((opening, ending) if supported else (bad, ""))
    assert audit["source_bound_number_edit"]["accepted"] == (
        {"conclusion_1": opening + "\n" + ending} if supported else {})


@pytest.mark.parametrize('ambiguous', [False, True])
def test_missing_amount_can_use_one_adjacent_passage_without_rewriting_the_finding(ambiguous):
    from adaptive_document_agent.agent.appendix_conclusion_numbers import _missing_passage
    from adaptive_document_agent.models.executive_brief import ExecutiveBriefItem
    result, _ = fixture()
    lines = ['Initial design costs HK$8.1 million.' if ambiguous else 'Funding comes from cash.',
             'These estimates relate to product development.', 'Pilot testing costs HK$8.1 million.']
    result.document.pages[0].text = ' '.join(lines)
    passages = {}
    start = 0
    for i, line in enumerate(lines):
        text = line + (' ' if i < 2 else '')
        passages[str(i)] = dict(page=1, text=text, start=start, end=start + len(text))
        start += len(text)
    item = ExecutiveBriefItem(label='Pilot testing', text='The project estimates HK$8.1 million.',
                              evidence=[dict(page=1, text=lines[1])])
    assert _missing_passage(item, ['1'], passages, result) == (None if ambiguous else '2')


@pytest.mark.parametrize('alternative', ['The plan concerns equipment.', 'The plan costs HK$43.7 million.'])
def test_disputed_currency_requires_valid_rewrite_on_fixed_evidence(alternative):
    from types import SimpleNamespace
    from adaptive_document_agent.agent.source_appendix_review import AppendixDisposition
    from adaptive_document_agent.agent.appendix_conclusion_numbers import repair_conclusion_numbers
    result, _ = fixture()
    proof = 'The plan concerns equipment. Estimated development costs (HK$ in million) Equipment 43.7'
    result.document.pages[0].text = proof
    bad = 'Equipment costs HK$43.7 million.'
    section = AppendixDisposition(section_id='plan', disposition='include', reason='Assess the uses.',
        references=['p'], conclusions=[dict(label='Plan', text=bad, references=['p'])])
    def generate(messages, schema, **kwargs):
        assert 'currency or magnitude' in str(messages)
        return schema(conclusion_1=[bad, alternative])
    ok = repair_conclusion_numbers(SimpleNamespace(generate_structured=generate), result,
        {'plan': section}, {'p': {'page': 1, 'text': proof}}, {})
    assert ok == ('HK$' not in alternative)
    assert section.conclusions[0].text == (alternative if ok else bad)
    assert section.conclusions[0].references == ['p']
