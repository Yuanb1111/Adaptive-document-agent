from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.closing_balance_dates import defined_closings, definition_quotes


def test_adjacent_definitions_retain_the_literal_passage_and_page():
    original = '“3M2021”   the three months ended April 30, 2021\n\n“3M2022” the three months ended April 30, 2022'
    pages = [SimpleNamespace(text=original, page_number=7)]
    definitions = defined_closings(pages, {'3M2021', '3M2022'})
    assert {k: v[0] for k,v in definitions.items()} == {'3M2021':'2021-04-30','3M2022':'2022-04-30'}
    quote, = definition_quotes(pages,definitions)
    assert quote.page == 7 and quote.text == ' '.join(original.split())
    pages[0].text = original.replace('\n\n','\nAnother definition\n')
    assert len(definition_quotes(pages,definitions)) == 2


@pytest.mark.parametrize('definition', [
    '“3M2022” the three months ended April 30, 2021',
    '“3M2022” the six months ended April 30, 2022',
    '“3M2022” the three months ended February 30, 2022',
    '“3M2022” the three months ended April 30, 2022 (example)',
    '“3M2022” the three months ended April 30, 2022\n“3M2022” the three months ended June 30, 2022',
    '3M2022 revenue increased through April 30, 2022',
])
def test_missing_or_ambiguous_calendar_definition_does_not_authorize_an_as_of_date(definition):
    pages = [SimpleNamespace(text=definition, page_number=2)]
    assert not defined_closings(pages,{'3M2022'})
