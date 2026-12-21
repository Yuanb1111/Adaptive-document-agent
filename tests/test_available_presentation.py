"""A failed optional draft must never overwrite the standard reviewed publication."""
from types import SimpleNamespace

import pytest
from adaptive_document_agent.agent import decision_edition as edition
from adaptive_document_agent.services.llm.exceptions import PrivacyViolationError, LLMResponseError
from adaptive_document_agent.services.executive_brief import restore_percentage_symbols
from adaptive_document_agent.services.presentation_language import _page_footer
from adaptive_document_agent.services.report_language import _calendar_copy


@pytest.mark.parametrize('error',[ValueError('unsupported draft'), LLMResponseError('invalid response')])
def test_retain_independently_reviewed_source(monkeypatch,error):
    from copy import deepcopy
    original = SimpleNamespace(decision_edition=None,validation_warnings=[],llm_usage=[],
                               presentation_plan=['original'])
    original.model_copy = lambda **kwargs:deepcopy(original)
    monkeypatch.setattr(edition,'is_complete',lambda result:True)
    def fail(gateway, result, **kwargs):
        result.presentation_plan.clear()
        result.decision_edition = {'draft': 'incomplete'}
        raise error
    monkeypatch.setattr(edition,'prepare_decision_edition',fail)
    edition.prepare_available_edition(SimpleNamespace(usage=[{'status':'success'}]),original)
    assert original.decision_edition is None and original.presentation_plan == ['original']
    assert original.validation_warnings[0].code=='standard_presentation_retained'
    assert len(original.llm_usage)==1


def test_do_not_catch_privacy_errors_or_override_an_invalid_approval(monkeypatch):
    original = SimpleNamespace(decision_edition=None,model_copy=lambda **kw:None)
    monkeypatch.setattr(edition,'is_complete',lambda result:True)
    def fail(*args,**kwargs):
        raise PrivacyViolationError('blocked')
    monkeypatch.setattr(edition,'prepare_decision_edition',fail)
    with pytest.raises(PrivacyViolationError):
        edition.prepare_available_edition(None,original)
    original.decision_edition={'draft':'forged'}
    with pytest.raises((KeyError, ValueError)):
        edition.prepare_available_edition(None,original)


def test_footer_recognizes_only_real_canonical_ranges():
    assert _page_footer('Source: Document disclosures (p. 1-2, 5)',{1,2,5})
    for span in ('1-3','1-9999999','1, 2','5, 1','0','1.5','1) invented (2'):
        assert not _page_footer(f'Source: Document disclosures (p. {span})',{1,2,5})


def test_percent_cannot_be_injected_into_a_calendar_year():
    phrase='Sales in 2020 to 2024 grew by 30'
    assert restore_percentage_symbols(phrase,['2020% and 30%'])==phrase+'%'
    assert restore_percentage_symbols('Gain of 2020%',['2020%'])=='Gain of 2020%'
    old = {'Sales in 2020%':'Sales in 2020%'}
    assert _calendar_copy(old)=={'Sales in 2020':'Sales in 2020'}
    assert _calendar_copy({'Gain of 2020%':'Gain of 2020%'})=={}
