import json
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent import linked_decision_brief as decisions
from adaptive_document_agent.agent.chart_driver_wording import revise_driver_wording
from adaptive_document_agent.agent.reported_source_context import QualifiedSourceCopy
from adaptive_document_agent.models.executive_brief import BriefQuote


@pytest.mark.parametrize('reason,expected', [
    ('On p. 1, "remained unchanged" implies a trend. Describe the one dated balance.', True),
    ('On p. 2, "remained unchanged" omits later evidence.', False),
    ('On p. 1, "available" appears in both explanations.', False),
    ('On p. 1, add material context from the new table.', False),
])
def test_quoted_review_edits_only_its_existing_driver_and_physical_proof(monkeypatch, reason, expected):
    from adaptive_document_agent.agent.chart_driver_wording import revise_quoted_chart_descriptions
    from adaptive_document_agent.agent import retained_description_revision
    proof = BriefQuote(page=1, text='The available balance was disclosed at the reporting date.')
    page = SimpleNamespace(companion_ids=[], source_context=[
        QualifiedSourceCopy(scope='Balances', description='Reports the available balance remained unchanged.', quote=proof),
        QualifiedSourceCopy(scope='Funding', description='Describes available sources of funding.', quote=proof)])
    selection = SimpleNamespace(decisions=[SimpleNamespace(insight_id='finding', page=page)])
    pages = [SimpleNamespace(page_number=i, text=proof.text) for i in (1, 2)]
    result = SimpleNamespace(observations=[], document=SimpleNamespace(pages=pages),
                             profile=SimpleNamespace(report_requirements=None))
    def revise(gateway, frozen, purposes, **kwargs):
        assert frozen is page and purposes == {'context-0': reason}
        return 'revised'
    monkeypatch.setattr(retained_description_revision, 'revise_descriptions', revise)
    actual = revise_quoted_chart_descriptions(None, result, selection, {'finding': (None, set())},
                                              {'source_pages': []}, {'finding': [reason]})
    assert actual == ({'finding': 'revised'} if expected else {})


@pytest.mark.parametrize('capacity', [2, 3])
def test_later_edits_preserve_previous_review_sources_and_recheck_every_link(monkeypatch, capacity):
    import adaptive_document_agent.agent.brief_decision_compression as compression
    exhibits = {name: dict(title=name, pdf_pages=[i]) for i, name in enumerate(['sales', 'orders', 'costs'], 1)}
    blocks = {f'p{i}_b1': dict(page=i, text=f'Original disclosure for {name}.')
              for i, name in enumerate(exhibits, 1)}
    points = [dict(heading=name, judgment='Monitor the original disclosure closely.',
                   exhibit_ids=[name], source_block_ids=[f'p{i}_b1']) for i, name in enumerate(exhibits, 1)]
    result = SimpleNamespace(validation_warnings=[], profile=None)
    monkeypatch.setattr(decisions, 'instruction_messages', lambda _: [])
    monkeypatch.setattr(decisions, 'validate_executive_brief', lambda *args, **kwargs: [])
    monkeypatch.setattr(compression, 'validate_executive_brief', lambda *args, **kwargs: [])
    monkeypatch.setattr(decisions, 'context_key', lambda *args: 'case')
    monkeypatch.setattr(decisions, 'save_checks', lambda *args: None)
    objections = ['Check the observed cost in p3_b1.', 'Explain the forecast assumptions in p1_b1.']
    checks = []

    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            if schema is decisions.DecisionDraft:
                return schema(title='Assessment', points=points[:2])
            if schema is decisions.DecisionReview:
                if checks:
                    assert packet['previous_review_questions']['0'] == [[q] for q in objections[:len(checks)]]
                checks.append(packet['reader_links'])
                issue = (objections + [''])[len(checks)-1]
                return schema(verdicts=[dict(point=i, issue=issue if i == 0 else '')
                                        for i in range(len(checks[-1]))])
            if schema.__name__ == 'DecisionTextAmendment':
                assert capacity == 2 and packet['earlier_review_questions'] == [[objections[0]]]
                return schema(edit=None)
            if schema.__name__ == 'CondensedDecisionFinding':
                assert packet['point_0']['prior_review_questions'] == [[objections[0]]]
                assert set(packet['point_0']['source']) == {'p1_b1'}
                return schema(point_0=['Check the forecast against sales.'])
            assert schema.__name__ == 'DecisionRevisions'
            assert 'p3_b1' in packet['original_blocks']
            if len(checks) == 1:
                assert 'additional_point' not in schema.model_fields
                return schema(point_0={**points[0], 'judgment':'Compare the sales forecast. ' * 15})
            assert ('additional_point' in schema.model_fields) == (capacity > 2)
            extra = dict(additional_point=points[2]) if capacity > 2 else {}
            return schema(point_0={**points[0], 'judgment':'Compare the sales forecast. ' * 20}, **extra)

    brief = decisions.linked_decision_brief(Gateway(), result, dict(user_focus='Assess trends',
        output_limits=dict(maximum_findings=capacity), evidence_blocks=blocks), {}, [], exhibits)
    assert [len(check) for check in checks] == [2, 2, capacity]
    assert len(brief.items) == capacity and brief.items[1].label == 'orders'
    if capacity == 3:
        assert checks[-1][2] == dict(point=2, chart_links=['costs'], evidence_link_blocks_and_pdf_pages={'p3_b1':3})


def test_brief_includes_literal_qualifications_from_the_active_exhibit_only():
    from adaptive_document_agent.agent.brief_companion_context import add_exhibit_evidence
    from adaptive_document_agent.agent.brief_evidence_blocks import evidence_blocks
    pages = {1: 'Sales increased.\nSubject to approval.', 2: 'Delivery   requires approval.',
             3: 'Unrelated condition.'}
    excerpts = {1: 'Sales increased.'}
    slide = SimpleNamespace(slide_type='analysis', chart_ids=['chart'], insight_ids=['a'], source_pages=[1, 2])
    def decision(iid, quotes):
        return dict(insight_id=iid, decision='include', reason='Selected comparison',
                    page=dict(title='Sales', message='Confirm the stated conditions.', context_evidence=quotes))
    selection = dict(ordered_insight_ids=['a', 'b'], decisions=[
        decision('a', [dict(page=1, text='Subject to approval.'), dict(page=2, text='Delivery requires approval.')]),
        decision('b', [dict(page=3, text=pages[3])])])
    for _ in range(2):
        add_exhibit_evidence(excerpts, pages, [slide], selection)
    assert list(evidence_blocks(excerpts).values()) == [
        dict(page=1, text='Sales increased.'), dict(page=1, text='Subject to approval.'),
        dict(page=2, text=pages[2])]
    selection['decisions'][0]['page']['context_evidence'][1]['text'] = 'Delivery is unconditional.'
    with pytest.raises(ValueError, match='original page'):
        add_exhibit_evidence(excerpts, pages, [slide], selection)


@pytest.mark.parametrize(('final_objection', 'new_point'), [
    ('', False), ('The revised chart still omits a central measure.', False),
    ('State the condition for verifying the orders.', True),
])
def test_late_first_review_can_request_another_chart(monkeypatch, final_objection, new_point):
    exhibits = {name: dict(title=name, pdf_pages=[i]) for i, name in enumerate(['sales', 'orders', 'cash'], 1)}
    blocks = {f'p{i}_b1': dict(page=i, text=f'Original disclosure for {name}.')
              for i, name in enumerate(exhibits, 1)}
    points = [dict(heading=name, judgment='Monitor the original disclosure closely.',
                   exhibit_ids=[name], source_block_ids=[f'p{i}_b1']) for i, name in enumerate(exhibits, 1)][:2]
    points[0]['source_block_ids'] = ['unknown']
    result = SimpleNamespace(validation_warnings=[], profile=None)
    monkeypatch.setattr(decisions, 'instruction_messages', lambda _: [])
    monkeypatch.setattr(decisions, 'validate_executive_brief', lambda *args, **kwargs: [])
    monkeypatch.setattr(decisions, 'context_key', lambda *args: 'case')
    monkeypatch.setattr(decisions, 'save_checks', lambda *args: None)
    calls = []

    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            calls.append(schema.__name__)
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            if schema is decisions.DecisionDraft:
                return schema(title='Assessment', points=points)
            if schema is decisions.DecisionReview:
                # Simulate reasoning exhausting the former limit before a
                # complete set of findings can be returned.
                assert kwargs['max_tokens'] >= 5200 + 4 * 1000
                assert kwargs['allow_repair'] is False
                issues = ['', '']
                count = calls.count(schema.__name__)
                if count == 1:
                    issues[0] = 'Link cash to show the central measure.'
                elif count == 2:
                    issues[int(new_point)] = final_objection
                return schema(verdicts=[dict(point=i, issue=issue) for i, issue in enumerate(issues)])
            if 'point_1' in packet['findings']:
                edit = packet['findings']['point_1']['original']
                edit['judgment'] = 'Confirm the orders against the next original disclosure.'
                return schema(point_1=edit)
            edit = packet['findings']['point_0']['original']
            if 'DecisionReview' in calls:
                assert 'p3_b1' in packet['original_blocks'] and 'cash' in packet['exhibits']
                assert packet['other_findings'] == [points[1]]
                edit.update(exhibit_ids=['cash'], source_block_ids=['p3_b1'])
            elif calls.count('DecisionRevisions') == 3:
                edit['source_block_ids'] = ['p1_b1']
            return schema(point_0=edit)

    def run():
        return decisions.linked_decision_brief(Gateway(), result, dict(user_focus='Assess trends',
            output_limits=dict(maximum_findings=3), evidence_blocks=blocks), {}, [], exhibits)

    if final_objection and not new_point:
        with pytest.raises(ValueError, match=final_objection):
            run()
    else:
        assert run().items[0].analysis_slide_ids == ['cash']
    assert calls[-3:] == ['DecisionReview', 'DecisionRevisions', 'DecisionReview']
    assert len(calls) == (9 if new_point else 7)


def test_late_amendment_cannot_rescale_a_quantity_and_gets_a_fresh_point_review(monkeypatch):
    exhibits = {k: dict(title=k, pdf_pages=[1]) for k in ['sales', 'orders']}
    blocks = {'p1_b1': dict(page=1, text='Orders were USD 123,456 thousand.')}
    points = [dict(heading=k, judgment='Monitor outstanding orders closely.',
                   exhibit_ids=[k], source_block_ids=['p1_b1']) for k in exhibits]
    result = SimpleNamespace(validation_warnings=[], profile=None)
    monkeypatch.setattr(decisions, 'instruction_messages', lambda _: [])
    monkeypatch.setattr(decisions, 'context_key', lambda *args: 'case')
    monkeypatch.setattr(decisions, 'save_checks', lambda *args: None)
    monkeypatch.setattr(decisions, 'validate_executive_brief', lambda brief, *_a, **_k:
        ['Unsupported rounded quantity'] if '123.5 million' in brief.items[0].text else [])
    calls = []

    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            calls.append(schema.__name__)
            if schema is decisions.DecisionDraft:
                return schema(title='Review', points=points)
            if schema is decisions.DecisionReview:
                issue = ['Explain concentration.', 'State the remaining level.', ''][calls.count('DecisionReview') - 1]
                return schema(verdicts=[dict(point=0, issue=issue), dict(point=1, issue='')])
            if schema.__name__ == 'DecisionTextAmendment':
                return schema(edit=dict(before='closely', after='at USD 123.5 million'))
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            finding = packet['findings']['point_0']
            edit = finding['original']
            if calls.count('DecisionRevisions') == 1:
                edit['source_block_ids'] = ['unknown']
            elif calls.count('DecisionRevisions') == 2:
                edit['source_block_ids'] = ['p1_b1']
            elif calls.count('DecisionRevisions') == 3:
                assert finding['issue'] == ['State the remaining level.', 'Unsupported rounded quantity']
                assert 'million' not in edit['judgment']
                edit['judgment'] = 'Monitor outstanding orders at USD 123,456 thousand.'
            return schema(point_0=edit)

    brief = decisions.linked_decision_brief(Gateway(), result, dict(user_focus='Assess trends',
        output_limits=dict(maximum_findings=2), evidence_blocks=blocks), {}, [], exhibits)
    assert '123,456 thousand' in brief.items[0].text
    assert calls[-3:] == ['DecisionTextAmendment', 'DecisionRevisions', 'DecisionReview']


@pytest.mark.parametrize('code', ['non_monotonic_claim', 'direction_scope_ambiguous'])
def test_claim_without_a_repair_span_returns_its_business_error(monkeypatch, code):
    from adaptive_document_agent.agent.retained_page_sources import AuthoredPageErrors, validate_authored_pages
    from adaptive_document_agent.models import ValidationIssue
    from adaptive_document_agent.validation.claim_validator import ClaimValidator
    from tests.test_retained_source_citations import fixture

    result, context, selection = fixture()
    issue = ValidationIssue(code=code, severity='error', stage='presentation',
                            message='The selected series cannot support this movement.')
    monkeypatch.setattr(ClaimValidator, 'validate_slide', lambda *_: [issue])
    spans = {}
    with pytest.raises(AuthoredPageErrors) as exc:
        validate_authored_pages(selection, context, result, direction_spans=spans)
    assert issue.message in exc.value.by_insight[selection.ordered_insight_ids[0]]
    assert not spans


@pytest.mark.parametrize('ids,valid', [(['calculated-1'], True), (['foreign'], False),
                                        (['calculated-1','calculated-1'], False)])
def test_focused_chart_repair_can_append_only_a_menu_calculation(monkeypatch, ids, valid):
    from adaptive_document_agent.agent import chart_driver_wording as wording
    from adaptive_document_agent.agent.retained_analysis import RetainedPage
    monkeypatch.setattr(wording, 'instruction_messages', lambda _: [])
    driver = QualifiedSourceCopy(scope='Costs', description='reports stable costs.',
                                 quote=BriefQuote(page=1,text='Costs remained stable.'))
    page = RetainedPage.model_construct(title='Costs', message='Analyze the cost growth.',
                                        source_context=[driver])
    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            return schema(edits=[], calculation_ids=ids)
    rate = 'Calculated CAGR for costs was 10.0% from FY2020 to FY2022.'
    def run():
        return wording._revise_page(Gateway(), SimpleNamespace(profile=None,document=SimpleNamespace(pages=[])),
                                    page, 'Explain the compound change.', {'calculated-1': rate})
    if valid:
        edited = run()
        assert edited.message == page.message + ' ' + rate and edited.source_context == [driver]
    else:
        with pytest.raises(ValueError, match='distinct unpublished calculated rates'):
            run()


@pytest.mark.parametrize('phrase, valid', [('mainly reflects', True), ('separate expense', False)])
def test_wording_revision_is_bound_to_the_same_drivers_original_quote(monkeypatch, phrase, valid):
    from adaptive_document_agent.agent import chart_driver_wording as wording
    from adaptive_document_agent.agent.retained_analysis import RetainedPage
    monkeypatch.setattr(wording, 'instruction_messages', lambda _: [])
    drivers = [QualifiedSourceCopy(scope='Period', description=desc, quote=BriefQuote(page=i, text=quote))
               for i, (desc, quote) in enumerate([
                   ('describes investment and recruitment.', 'The change mainly reflects investment.'),
                   ('identifies a separate expense.', 'Recruitment is a separate expense.')], 1)]
    page = RetainedPage.model_construct(title='Cost drivers', message='The source explains the costs.', source_context=drivers)
    selection = SimpleNamespace(decisions=[SimpleNamespace(insight_id='cost', page=page)])
    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            return schema(edits=[dict(driver_index=0, description='attributes the change mainly to investment.',
                                      supporting_phrases=[phrase])])
    def run():
        return revise_driver_wording(Gateway(), SimpleNamespace(profile=None, document=SimpleNamespace(pages=[])),
                                     selection, {'cost': 'Clarify attribution.'})
    if valid:
        edited = run()['cost'].source_context
        assert edited[0].description != drivers[0].description and edited[0].quote == drivers[0].quote
        assert edited[1] == drivers[1]
    else:
        with pytest.raises(ValueError, match='own literal source'):
            run()


@pytest.mark.parametrize('separate', [True, False])
def test_wording_input_can_reference_many_fragments_but_requires_four_exact_quotes(separate):
    from adaptive_document_agent.agent.chart_driver_wording import DriverWordingEdit
    from adaptive_document_agent.agent.chart_decision_context import _pack_driver_quotes
    from pydantic import ValidationError
    refs = [f'row {i} original evidence' for i in range(6)]
    edit = DriverWordingEdit(driver_index=0, description='Describes the reporting periods.',
                             supporting_phrases=[refs[0]], additional_passages=refs)
    original = (' Unrelated text. ' if separate else '\n').join(refs)
    quotes = [BriefQuote(page=1, text=ref) for ref in edit.additional_passages]
    if separate:
        with pytest.raises(ValueError, match='four distinct quotations'):
            _pack_driver_quotes(quotes, {1: original})
    else:
        packed = _pack_driver_quotes(quotes, {1: original})
        assert len(packed) == 1 and packed[0].text == original
    with pytest.raises(ValidationError):
        DriverWordingEdit.model_validate({**edit.model_dump(), 'additional_passages': refs * 3})


def test_section_reference_repair_cannot_change_conclusions_or_cross_pages():
    from adaptive_document_agent.agent.appendix_section_references import fit_section_references
    from adaptive_document_agent.agent.source_appendix_review import ReceivedAppendixDispositions, AppendixDispositions

    keys = [f'P5.{i}' for i in range(1, 7)]
    passages = {k: dict(page=5, text=f'Original passage {k}.') for k in keys}
    proposal = ReceivedAppendixDispositions(sections=[dict(section_id='terms', disposition='include',
        reason='Material subscription conditions.', references=keys, conclusions=[dict(label='Pricing',
        text='Verify these terms before relying on historical pricing.', references=keys)])])
    proof = proposal.sections[0].conclusions[0].model_copy(deep=True)
    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            return schema(section_0=[keys[-1], keys[1]])

    checks = {'terms': SimpleNamespace(pages=[5])}
    passages[keys[-1]]['page'] = 6
    with pytest.raises(ValueError, match='own reviewed pages'):
        fit_section_references(Gateway(), proposal, passages, checks, {})
    passages[keys[-1]]['page'] = 5
    fit_section_references(Gateway(), proposal, passages, checks, {})
    final = AppendixDispositions.model_validate(proposal.model_dump()).sections[0]
    assert final.references == [keys[-1], keys[1]] and final.conclusions == [proof]


def test_enumerated_calendar_years_require_the_same_literal_period_list():
    from adaptive_document_agent.agent.source_context_periods import mask_source_periods
    text = 'Sales were concentrated in each year of 2021, 2022 and 2023.'
    proof = 'In each year of 2021, 2022 and 2023, customers bought these products.'
    assert not any(year in mask_source_periods(text, proof) for year in ('2021', '2022', '2023'))
    assert '2024' in mask_source_periods(text.replace('2023', '2024'), proof)
    assert '2021' in mask_source_periods(text, 'The amounts were 2021, 2022 and 2023.')


@pytest.mark.parametrize('before, valid', [('on demand', True), ('unpublished text', False)])
def test_scoped_decision_amendment_preserves_sources_and_the_other_findings(before, valid):
    from adaptive_document_agent.agent.decision_text_amendment import amend_linked_decision
    points = [dict(heading=key, judgment='Growth depends on demand.', source_block_ids=['p1_b1'], exhibit_ids=['mix'])
              for key in ['Sales', 'Financing']]
    draft = decisions.DecisionDraft(title='Outlook', points=points)
    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            return schema(edit=dict(before=before, after='on repeat demand from its main market'))
    packet = dict(original_blocks={'p1_b1': dict(page=1,text='Repeat demand in the main market.')},
                  exhibits={'mix': dict(title='Mix',pdf_pages=[1])})
    fixed = amend_linked_decision(Gateway(),draft,0,[['Prior concern'],['Current concern']],packet)
    if valid:
        assert fixed.points[0].judgment == 'Growth depends on repeat demand from its main market.'
        assert fixed.points[0].exhibit_ids == draft.points[0].exhibit_ids
        assert fixed.points[0].source_block_ids == draft.points[0].source_block_ids
        assert fixed.points[1] == draft.points[1]
        assert draft.points[0].judgment == 'Growth depends on demand.'
    else:
        assert fixed is None


@pytest.mark.parametrize('reasons', [('length', 'stop'), ('length', 'length'), ('stop',)])
def test_decision_amendment_only_retries_proven_truncation_once(reasons):
    from adaptive_document_agent.agent.decision_text_amendment import amend_linked_decision
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    from tests.test_source_coverage import gateway
    draft = decisions.DecisionDraft(title='Outlook', points=[
        dict(heading=k, judgment='Growth depends on demand.', source_block_ids=['p1'], exhibit_ids=['mix'])
        for k in ['Sales', 'Financing']])
    packet = dict(original_blocks={'p1': dict(page=1, text='Repeat demand matters.')},
                  exhibits={'mix': dict(title='Mix', pdf_pages=[1])})
    success = reasons == ('length', 'stop')
    gw = gateway([''] + ([dict(edit=dict(before='on demand', after='on repeat demand'))] if success else ['']))
    gw.cache_enabled = False
    generate, limits = gw.client.generate_text, []
    def simulate(*args, **kwargs):
        response = generate(*args, **kwargs)
        response.usage.finish_reason = reasons[len(limits)]
        limits.append(kwargs['max_tokens'])
        return response
    gw.client.generate_text = simulate
    def amend():
        return amend_linked_decision(gw, draft, 0, [['Clarify repeat demand']], packet)
    if success:
        revised = amend()
        assert revised.points[0].judgment == 'Growth depends on repeat demand.'
        assert revised.points[1] == draft.points[1]
    else:
        with pytest.raises(LLMStructuredOutputError):
            amend()
    assert len(limits) == len(reasons)
    if len(limits) == 2:
        assert limits[1] > limits[0] > 2200
        assert gw.client.calls[0] == gw.client.calls[1]


@pytest.mark.parametrize('choice', ['cash', None, 'foreign'])
def test_missing_chart_citation_must_be_selected_from_that_charts_pages(choice):
    from adaptive_document_agent.agent.decision_exhibit_citations import repair_exhibit_citations
    blocks = {k:dict(page=i,text=f'Original source passage on {k}.') for i,k in enumerate(('sales','cash','foreign'),1)}
    exhibits = {'A':dict(pdf_pages=[1]),'B':dict(pdf_pages=[2])}
    points = [dict(heading=k,judgment='Assess the disclosed funding needs.',exhibit_ids=[k],source_block_ids=['sales'])
              for k in exhibits]
    draft = decisions.DecisionDraft(title='Assessment',points=points)
    class Gateway:
        def generate_structured(self,messages,schema,**kwargs):
            return schema(exhibit_1=choice)
    def bind():
        return repair_exhibit_citations(Gateway(), draft, 1, exhibits, blocks, None)
    if choice == 'foreign':
        with pytest.raises(ValueError):
            bind()
    elif choice is None:
        assert bind() is None
    else:
        patched = bind()
        assert patched.points[1].source_block_ids == ['sales','cash']
        assert patched.points[0] == draft.points[0] and patched.points[1].judgment == draft.points[1].judgment
        decisions._bind(patched,exhibits,blocks,2)
