import pytest

from adaptive_document_agent.agent.source_wrapped_quote import complete_opening_line
from adaptive_document_agent.models.executive_brief import BriefQuote


def test_only_the_wrapped_sentence_is_added_to_evidence():
    tail = 'was 18.4 units. Another sentence follows.'
    page = 'Earlier discussion.\r\n\r\nFor 2023 the output\r\n' + tail
    quote = complete_opening_line(BriefQuote(page=2, text=tail), page)
    assert quote == BriefQuote(page=2, text='For 2023 the output\r\nwas 18.4 units.')


@pytest.mark.parametrize('page', [
    'For 2023 the output\n\nwas 18 units.',
    'Earlier discussion ended.\nwas 18 units.',
    'Output was 18 units. Another item was 18 units.',
    'An earlier unfinished line\nFor 2023 output\nwas 18 units.',
])
def test_separate_or_ambiguous_source_lines_are_not_joined(page):
    assert complete_opening_line(BriefQuote(page=2, text='was 18 units.'), page) is None
