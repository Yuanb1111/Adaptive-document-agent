from types import SimpleNamespace

import pytest

from adaptive_document_agent.services.brief_row_quantities import quoted_row_quantities


def source_row():
    def line(text, x, y, width):
        return dict(text=text, bbox=[x, y, x + width, y + 5])
    text = 'Price\n(USD in\nthousand) N/A 9.8 (7.4) 4. 8'
    heading = [line('(USD in', 0, 10, 18)]
    row = [line('thousand)', 0, 15, 24), line('N/A', 30, 15, 8), line('9.8', 45, 15, 8),
           line('(7.4)', 60, 15, 10), line('4. 8', 75, 15, 10)]
    return SimpleNamespace(text=text, reading_rotation=0, text_blocks=[dict(lines=heading), dict(lines=row)])


def test_only_intact_positioned_cells_inherit_their_complete_quoted_row_unit():
    page = source_row()
    assert quoted_row_quantities(page, page.text, page.text) == {
        ('us$', '9.8', 'thousand'), ('us$', '-7.4', 'thousand')}
    assert not quoted_row_quantities(page, page.text.split('in\n')[1], page.text)
    assert not quoted_row_quantities(page, page.text, page.text.removesuffix(' 4. 8'))


@pytest.mark.parametrize('change', ['competing_header', 'overlap', 'different_baseline', 'repeated_row'])
def test_ambiguous_or_incomplete_row_geometry_confers_no_unit(change):
    page = source_row()
    if change == 'competing_header':
        page.text_blocks[0]['lines'].append(dict(text='(RMB in', bbox=[0, 10, 18, 15]))
    elif change == 'overlap':
        page.text_blocks[1]['lines'][2]['bbox'] = [35, 15, 44, 20]
    elif change == 'different_baseline':
        page.text_blocks[1]['lines'][2]['bbox'] = [45, 24, 53, 29]
    else:
        page.text += '\n' + page.text
    assert not quoted_row_quantities(page, page.text, page.text)
