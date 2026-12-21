"""A measured assertion must retain its own subject, raw unit, dates and evidence."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.summary_read_binding import bind_reading
from adaptive_document_agent.agent.summary_reader import SummaryReadBatch
from adaptive_document_agent.models import DocumentPage, DocumentProfile, ParsedDocument, PipelineResult
from adaptive_document_agent.models.summary import SummaryFactRef, SummaryReview, SummarySlideItem
from adaptive_document_agent.services.compact_summary import compact_item_errors
from adaptive_document_agent.services.summary_source import source_blocks
from adaptive_document_agent.services.summary_validation import reading_errors


SOURCE = ('Regional freight sales reached USD17 million in 2021.\n'
          'A separate division had a share of 8% in 2021.\n'
          'Regional freight sales are projected to reach USD34 million by 2028,\n'
          'with a growth rate of 12% from 2021 to 2028.')
CLAIM = ('Regional freight sales were USD17 million in 2021 and are projected to reach '
         'USD34 million by 2028, with a growth rate of 12% from 2021 to 2028.')


def link(subject, raw, period, line, role='reported'):
    return dict(subject=subject, source_subject=subject, value_text=raw, period_text=period,
                source_line=line, role=role)


LINKS = [link('Regional freight sales', 'USD17 million', '2021', 1),
         link('Regional freight sales', 'USD34 million', '2028', 3, 'forecast'),
         link('growth rate', '12%', '2021 to 2028', 4, 'unspecified')]


def read(text=CLAIM, source=SOURCE, start=3, links=None, part_start=1, page=None):
    result = PipelineResult(document=ParsedDocument(document_id='x', sha256='hash', safe_filename='source.pdf',
        page_count=1, pages=[page or DocumentPage(page_number=1, text=source)]), profile=DocumentProfile())
    blocks = source_blocks(result, [1])
    end = len(source.splitlines())
    fact = dict(label='Performance', text=text, quote_start_line=start, quote_end_line=end)
    if links is not None:
        fact['value_links'] = links
    parts = [dict(block_id=blocks[0].id, start_line=part_start, end_line=end, title='Activity',
                  reading_note='The values have different scopes.', role='content', facts=[fact])]
    if part_start > 1:
        parts.insert(0, dict(parts[0], start_line=1, end_line=part_start-1, facts=[]))
    batch = SummaryReadBatch(parts=parts)
    bound, errors = bind_reading(batch, blocks, result, {})
    review = SummaryReview(document_id='x', document_sha256='hash', source_pages=[1],
                           source_blocks=blocks, parts=bound)
    return review, result, errors + reading_errors(review, result, complete_scope=False)


@pytest.mark.parametrize('links', [None, LINKS])
def test_narrow_declared_quote_is_retained_while_each_occurrence_owns_its_proof(links):
    review, result, errors = read(links=links)
    assert not errors
    loaded = SummaryReview.model_validate_json(review.model_dump_json())
    assert not reading_errors(loaded, result, complete_scope=False)
    fact = loaded.parts[0].facts[0]
    proof = fact.value_evidence
    assert proof.declared_quote == '\n'.join(SOURCE.splitlines()[2:])
    assert proof.quote_start_line == 3 and proof.page == 1 and proof.block_id == loaded.parts[0].block_id
    assert [v.source_line for v in proof.values] == [1, 3, 4]
    assert [v.periods for v in proof.values] == [('2021',), ('2028',), ('2021', '2028')]
    assert [v.subject for v in proof.values] == ['Regional freight sales'] * 2 + ['growth rate']
    assert proof.values[1].role == 'forecast'
    for v in proof.values:
        assert SOURCE[v.source_start:v.source_end] == v.source_value
        assert CLAIM[v.start:v.end] == v.value_text
        assert v.source_quote in SOURCE and 'separate division' not in v.source_quote
    assert proof.values[-1].unit == '%'
    assert proof.values[0].unit == 'million' and proof.values[0].currency


@pytest.mark.parametrize('before,after', [
    ('USD17', 'USD19'), ('USD17', 'EUR17'), ('USD17', 'USD-17'), ('17 million', '17 billion'),
    ('USD17', 'USD34'), ('USD34', 'USD17'), ('by 2028', 'by 2021'), ('in 2021', 'in 2028'),
    ('2021 to 2028', '2028 to 2021'), ('12%', '8%'), ('12%', '12 million'),
    ('Regional freight', 'Domestic textile'), ('growth rate', 'unrelated margin'),
    ('are projected to reach', 'reached'), ('USD34 million', 'USD34 million per sale'),
    ('USD17 million', '17'), (' by 2028', ''),
])
def test_compound_fact_cannot_borrow_another_value_unit_role_or_period(before, after):
    assert read(CLAIM.replace(before, after))[2]


@pytest.mark.parametrize('index,field,value', [
    (0, 'source_line', 2), (1, 'source_line', 1), (1, 'period_text', '2021'),
    (1, 'role', 'reported'), (0, 'subject', 'growth rate'), (2, 'source_subject', 'sales'),
    (2, 'value_text', '8%'), (2, 'period_text', '2028')
])
def test_declaration_cannot_override_the_text_or_source(index, field, value):
    links = deepcopy(LINKS)
    links[index][field] = value
    assert read(links=links)[2]


def test_partial_declarations_and_cross_part_recovery_fail_closed():
    assert read(links=[])[2]
    assert read(links=LINKS[:2])[2]
    assert read(part_start=2)[2]
    assert read(part_start=2, links=LINKS)[2]
    assert read(source=SOURCE.splitlines()[0] + '\n' + SOURCE, start=4)[2]


def test_duplicate_amounts_are_distinct_occurrences_and_line_can_disambiguate():
    source = 'Export sales were USD17 million in 2021.\nExport sales were USD17 million in 2028.'
    claim = 'Export sales were USD17 million in 2021 and USD17 million in 2028.'
    review, _, errors = read(claim, source, 2)
    assert not errors
    values = review.parts[0].facts[0].value_evidence.values
    assert values[0].start != values[1].start and values[0].source_line != values[1].source_line
    links = [link('Export sales', 'USD17 million', '2021', 2), link('Export sales', 'USD17 million', '2028', 3)]
    assert not read(claim, source.splitlines()[0] + '\n' + source, 3, links)[2]


@pytest.mark.parametrize('mutation', ['remove', 'swap', 'source', 'period', 'block', 'wording'])
def test_saved_proof_is_rederived_even_after_successful_validation(mutation):
    review, result, errors = read(links=LINKS)
    assert not errors
    fact = review.parts[0].facts[0]
    proof = fact.value_evidence
    first, second, rate = proof.values
    if mutation == 'remove':
        fact.value_evidence = None
    elif mutation == 'wording':
        fact.text = fact.text.replace('by 2028', 'by 2021')
    elif mutation == 'block':
        fact.value_evidence = proof.model_copy(update={'block_id': 'other'})
    else:
        changes = {'source': {'source_value': 'USD34 million'}, 'period': {'periods': ('2028',)}}
        values = (second, first, rate) if mutation == 'swap' else (
            first.model_copy(update=changes[mutation]), second, rate)
        fact.value_evidence = proof.model_copy(update={'values': values})
    assert reading_errors(review, result, complete_scope=False)


def test_compact_edit_cannot_use_intervening_numbers_or_switch_dates():
    review, result, errors = read()
    assert not errors
    part = review.parts[0]
    fact = part.facts[0]
    item = SummarySlideItem(label=fact.label, text=CLAIM, part_ids=[part.id], source_pages=[1],
        source_refs=[SummaryFactRef(part_id=part.id, fact_index=0)], source_quote=fact.source_quote)
    assert not compact_item_errors(item, review, result)
    for before, after in [('by 2028', 'by 2021'), ('12%', '8%'), ('USD17', 'USD34')]:
        assert compact_item_errors(item.model_copy(update={'text': CLAIM.replace(before, after)}), review, result)


def test_same_sentence_subjects_cannot_exchange_values():
    source = 'Exports were USD25 million in 2022 and imports were USD60 million in 2022.'
    assert not read(source.replace('were', 'reached'), source, 1)[2]
    assert read(source.replace('25', '60').replace('imports were USD60', 'imports were USD25'), source, 1)[2]


def test_explicit_counts_keep_their_own_source_subject():
    source = 'Warehouse deliveries reached 43 in 2020.\nWarehouse deliveries reached 54 in 2022.'
    links = [link('Warehouse deliveries', '43', '2020', 1), link('Warehouse deliveries', '54', '2022', 2)]
    claim = 'Warehouse deliveries were 43 in 2020 and 54 in 2022.'
    review, _, errors = read(claim, source, 2, links)
    assert not errors
    assert [v.source_value for v in review.parts[0].facts[0].value_evidence.values] == ['43', '54']


def test_mixed_prefix_and_suffix_years_are_distinct():
    claim = ('In 2021, regional freight sales were USD17 million and are projected to reach '
             'USD34 million by 2028.')
    review, _, errors = read(claim)
    assert not errors
    assert [v.periods for v in review.parts[0].facts[0].value_evidence.values] == [('2021',), ('2028',)]
    assert read(claim.replace('In 2021', 'In 2028'))[2]


def test_original_grid_coordinates_survive_percentage_header_and_date_lists():
    from tests.test_brief_table_geometry import _page
    page = _page()
    claim = 'Group margins were 11.2% and 22.8% in 2018 and 2019, respectively.'
    links = [link('Group', '11.2%', '2018', 7), link('Group', '22.8%', '2019', 7)]
    review, _, errors = read(claim, page.text, 1, links, page=page)
    assert not errors
    a, b = review.parts[0].facts[0].value_evidence.values
    assert a.table_id and a.table_id == b.table_id
    assert (a.row, a.column, b.row, b.column) == (2, 2, 2, 4)
    assert a.periods == ('FY2018',) and b.periods == ('FY2019',)
    assert a.source_value == '11.2' and a.unit == '%' and any('%' in h for h in a.headers)
    assert read(claim.replace('11.2%', '10.1%'), page.text, 1, page=page)[2]
    assert read(claim.replace('2018 and 2019', '2019 and 2018'), page.text, 1, page=page)[2]
    assert read(claim, page.text, 5, page=page)[2]


def test_original_row_label_can_be_more_concise_than_the_authored_metric():
    from tests.test_brief_table_geometry import _page
    page = _page()
    claim = 'Group margins were 11.2% and 22.8% in 2018 and 2019, respectively.'
    links = [dict(link('Group', raw, year, 7), subject='Group margins')
             for raw, year in [('11.2%', '2018'), ('22.8%', '2019')]]
    assert not read(claim, page.text, 1, links, page=page)[2]
    links[1]['source_subject'] = 'South'
    assert read(claim, page.text, 1, links, page=page)[2]


def test_full_editorial_passage_keeps_both_siblings_and_their_distinct_units():
    from adaptive_document_agent.agent.compact_summary import compact_input
    review, result, errors = read()
    assert not errors
    part = review.parts[0]
    other, _, errors = read('The separate division had an 8% share in 2021.', SOURCE, 1)
    assert not errors
    part.facts.append(other.parts[0].facts[0])
    part.bound_fact_indices = (0, 1)
    _, catalog = compact_input(review)
    (_, index, full), = catalog.values()
    assert full.evidence_only and index == 2
    assert compact_input(review)[1] == catalog and len(part.facts) == 3
    assert not reading_errors(review, result, complete_scope=False)
    for fact in part.facts[:2]:
        item = SummarySlideItem(label=fact.label, text=fact.text, part_ids=[part.id], source_pages=[1],
            source_refs=[SummaryFactRef(part_id=part.id, fact_index=index)], source_quote=full.source_quote)
        assert not compact_item_errors(item, review, result)
    item.text = CLAIM.replace('12%', '8%')
    assert compact_item_errors(item, review, result)


def test_full_editorial_table_checks_implicit_order_and_accepts_explicit_reverse_order():
    from tests.test_brief_table_geometry import _page
    from adaptive_document_agent.agent.compact_summary import compact_input
    page = _page()
    text = 'Group margins were 11.2% and 22.8% across the periods.'
    review, result, errors = read(text, page.text, 1, page=page)
    assert not errors
    _, catalog = compact_input(review)
    (part, index, full), = catalog.values()
    item = SummarySlideItem(label='Margins', text=text, part_ids=[part.id], source_pages=[1],
        source_refs=[SummaryFactRef(part_id=part.id, fact_index=index)], source_quote=full.source_quote)
    assert not compact_item_errors(item, review, result)
    item.text = 'Group margins were 22.8% and 11.2% across the periods.'
    assert compact_item_errors(item, review, result)
    item.text = 'Group margins were 22.8% and 11.2% in 2019 and 2018, respectively.'
    assert not compact_item_errors(item, review, result)
