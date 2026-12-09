from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft, _bind, _bind_seed, _review_packet
from adaptive_document_agent.services.executive_brief import validate_executive_brief
from tests.test_brief_comparison_table import fixture


def test_linked_finding_table_survives_binding_review_and_rebudgeting():
    result, original = fixture()
    item = original.items[0]
    quote = item.evidence[0]
    blocks = {'a': quote.model_dump()}
    charts = {'service': dict(pdf_pages=[quote.page])}
    point = dict(heading=item.label, judgment=item.text, comparison_table=item.comparison_table,
                 source_block_ids=['a'], exhibit_ids=['service'])
    other = dict(heading='Service planning', judgment='Review the capacity assumptions.', source_block_ids=['a'], exhibit_ids=['service'])
    draft = DecisionDraft(title='Decision', points=[point, other])
    brief = _bind(draft, charts, blocks, 2)
    assert not validate_executive_brief(brief, result) and brief.items[0].comparison_table == item.comparison_table
    packet = _review_packet(dict(original_blocks=blocks, exhibits=charts), draft, brief)
    assert packet['findings']['points'][0]['comparison_table']['rows'] == item.comparison_table.rows
    assert 'comparison_table' not in packet['findings']['points'][1]
    seed = _bind_seed(brief, blocks, {quote.page:quote.text}, result)
    assert _bind(seed, charts, blocks, 2) == brief
    draft.points[0].comparison_table.rows[1][1] = '333 months'
    assert validate_executive_brief(_bind(draft, charts, blocks, 2), result)
