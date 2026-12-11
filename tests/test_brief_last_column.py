import pytest

from adaptive_document_agent.models import DocumentPage
from adaptive_document_agent.services.brief_last_column import quoted_last_column
from adaptive_document_agent.services.source_quotes import normalize_quote


def source_grid(rows):
    lines = [dict(text=text, bbox=[x, y, right, y + 6])
             for y, cells in rows for text, x, right in cells]
    text = '\n'.join(' '.join(text for text, _, _ in cells) for _, cells in rows)
    return DocumentPage(page_number=7, text=text, text_blocks=[dict(lines=lines)])


def rows():
    return [(10, [('Period', 5, 25), ('Proposed work', 32, 78), ('(HK$ in million)', 90, 140)]),
            (22, [('Development', 5, 28), ('Prototype', 32, 78), ('14.2', 106, 120)]),
            (32, [('Continuation of scope', 32, 78)]),
            (42, [('Verification', 5, 28), ('Pilot tests', 32, 76), ('(6.5)', 104, 120)])]


def test_disjoint_quotations_select_one_exact_signed_cell_under_its_printed_header():
    page = source_grid(rows())
    header = page.text.splitlines()[0]
    assert quoted_last_column(page, list(map(normalize_quote, [header, 'Pilot tests (6.5)'])),
                              page.text) == {('hk$', '-6.5', 'million')}


@pytest.mark.parametrize('fault', ['partial_header', 'bare_number', 'excerpt', 'new_unit', 'grid_break',
                                   'shifted_column', 'duplicate_row', 'crossing_text', 'missing_first_cell'])
def test_column_evidence_requires_a_unique_cell_and_its_own_cited_unit(fault):
    grid = rows()
    if fault == 'new_unit':
        grid[2] = (32, [('Proposed work', 32, 78), ('(USD in million)', 90, 140)])
    elif fault == 'crossing_text':
        grid[2] = (32, [('The disposition of the assets changes', 5, 131)])
    elif fault == 'grid_break':
        grid[-1] = (90, grid[-1][1])
    elif fault == 'shifted_column':
        grid[-1][1][-1] = ('(6.5)', 92, 100)
    elif fault == 'duplicate_row':
        grid.append((52, grid[-1][1]))
    elif fault == 'missing_first_cell':
        grid.pop(1)
    page = source_grid(grid)
    header = '(HK$ in million)' if fault == 'partial_header' else page.text.splitlines()[0]
    value = '(6.5)' if fault == 'bare_number' else 'Pilot tests (6.5)'
    excerpt = header if fault == 'excerpt' else page.text
    assert not quoted_last_column(page, list(map(normalize_quote, [header, value])), excerpt)
