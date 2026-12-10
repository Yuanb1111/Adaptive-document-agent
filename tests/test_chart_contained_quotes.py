import pytest

from adaptive_document_agent.agent.chart_decision_context import _pack_driver_quotes
from adaptive_document_agent.models.executive_brief import BriefQuote


def test_extra_table_lines_already_in_unique_page_bound_quotes_keep_the_original_evidence():
    header = 'Year ended 2024   Five months ended 2025'
    rows = 'Operating activities (25)   Investing activities 18   Closing cash 42'
    page = header + '\nUnselected words\n' + rows
    q = lambda text: BriefQuote(page=2, text=text)
    quotes = [q(header),q(header[:15]),q(header[-15:]),q(rows),q('Operating activities (25)'),
              q('Investing activities 18'),q('Closing cash 42')]
    assert _pack_driver_quotes(quotes,{2:page}) == [q(header),q(rows)]


def test_repeated_text_or_another_physical_page_cannot_clear_the_quote_limit():
    common = 'Reported figure'
    lines = [common, common + ' is discussed elsewhere', 'Separate statement alpha',
             'Separate statement beta', 'Separate statement gamma']
    quotes = [BriefQuote(page=1, text=text) for text in lines]
    pages = {1:' | '.join(lines), 2:common}
    with pytest.raises(ValueError,match='four distinct quotations'):
        _pack_driver_quotes(quotes,pages)
    quotes[0] = BriefQuote(page=2,text=common)
    with pytest.raises(ValueError,match='four distinct quotations'):
        _pack_driver_quotes(quotes,pages)
