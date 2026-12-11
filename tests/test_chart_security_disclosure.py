from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.chart_security_disclosure import restore_security_disclosures


CAPTION = ('The filing states that bank loans reported as of 2024-06-30 were repayable on demand'
           '; a portion was secured by certificate deposits.')
QUOTE = ('As of June 30, 2024, bank loans of RMB39.8 million were secured by our '
         'certificate deposits of RMB40.0 million.')


def restore(caption=CAPTION, description=CAPTION, proofs=(QUOTE,), source=QUOTE, page=4):
    driver = SimpleNamespace(description=description, scope='2024-06-30',
                             proof_quotes=[SimpleNamespace(page=page, text=q) for q in proofs])
    result = SimpleNamespace(document=SimpleNamespace(pages=[SimpleNamespace(page_number=4, text=source)]))
    return restore_security_disclosures([caption], [driver], result)[0]


def test_quotes_complete_disclosure_from_own_page():
    restored = restore(source=QUOTE.replace('bank loans', 'bank\nloans'))
    assert restored == CAPTION.split(';')[0] + '. The filing states, “' + QUOTE + '”'
    assert restore(caption=restored) == restored


@pytest.mark.parametrize('kwargs', [
    {'caption': CAPTION.replace('bank loans', 'lease liabilities')},
    {'caption': CAPTION.replace('2024-06-30', '2024-10-31')},
    {'description': CAPTION.replace('bank loans', 'term deposits')},
    {'description': CAPTION.replace('2024-06-30', '2024-10-31')},
    {'proofs': (QUOTE.replace('39.8', '39.7'),)},
    {'page': 5},
    {'proofs': tuple(QUOTE.split(' were '))},
    {'proofs': (QUOTE.replace(' of RMB40.0 million', ''),),
     'source': QUOTE.replace(' of RMB40.0 million', '')},
    {'source': QUOTE.replace('certificate deposits', 'buildings'),
     'proofs': (QUOTE.replace('certificate deposits', 'buildings'),)},
    {'proofs': (QUOTE, QUOTE.replace('39.8', '39.7')),
     'source': QUOTE + ' ' + QUOTE.replace('39.8', '39.7')},
])
def test_preserves_caption_when_disclosure_cannot_be_bound(kwargs):
    assert restore(**kwargs) == kwargs.get('caption', CAPTION)
