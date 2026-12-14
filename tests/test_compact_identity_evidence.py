import pytest

from adaptive_document_agent.agent.compact_summary import _identity_evidence


def test_pdf_spacing_around_identity_label_preserves_value():
    _identity_evidence('stock_code', '0088', 'Stock code: 0088', 'Stock Code   :  0088\nExample')
    _identity_evidence('name', 'Example Ltd', 'Company: Example Ltd', 'Company   :  Example Ltd')


@pytest.mark.parametrize('quote,source', [
    ('Code: 0088', 'Code : 0089'),
    ('Code: 0088', 'Code : 00880'),
    ('0088', 'Code : 10088'),
    ('0088', 'Code : X0088'),
    ('Code: 0088', 'Code : 00 88'),
    ('Code: 0088', 'Code : alternate 0088'),
    ('Code: 0088', ''),
    ('Code 0088', 'Code : 0088'),
    ('Code: 0088', 'Code : 0088B elsewhere 0088'),
])
def test_identity_rejects_wrong_page_truncated_code_or_changed_quote(quote, source):
    with pytest.raises(ValueError):
        _identity_evidence('stock_code', '0088', quote, source)
