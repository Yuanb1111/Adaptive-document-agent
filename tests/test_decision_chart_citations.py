import json

import pytest

from adaptive_document_agent.agent.decision_exhibit_citations import repair_exhibit_citations
from adaptive_document_agent.agent.linked_decision_brief import DecisionDraft, _bind


@pytest.mark.parametrize('choice', ['match', 'none', 'wrong', 'mixed'])
def test_link_repair_reselects_only_cited_plotted_measures(choice):
    blocks = {k: dict(page=p, text=k + ' original data') for k,p in [('flows', 2), ('terms', 3), ('balance', 1)]}
    def chart(name, page, plotted=True):
        return dict(title=name, pdf_pages=[page], rows=[dict(measure=name, plotted=plotted, pdf_pages=[page])])
    charts = {'flow': chart('Cash flow', 2), 'balance': chart('Balances', 1),
              'unplotted': chart('Forecast', 3, False)}
    points = [dict(heading='Flow', judgment='Use cash movements to assess liquidity.',
                   exhibit_ids=['balance'], source_block_ids=['flows', 'terms']),
              dict(heading='Assets', judgment='Examine the asset balance.',
                   exhibit_ids=['balance'], source_block_ids=['balance'])]
    draft = DecisionDraft(title='Review', points=points)
    audit = {}
    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            packet = json.loads(messages[-1]['content'].split('\n', 1)[1].rsplit('\n', 1)[0])
            options = packet['existing_evidence_links']
            assert [(v['exhibit_id'], v['source_block_id']) for v in options.values()] == [('flow', 'flows')]
            links = [] if choice == 'none' else ['foreign' if choice == 'wrong' else next(iter(options))]
            return schema(exhibit_1='balance' if choice == 'mixed' else None, replacement_links=links)
    def run():
        return repair_exhibit_citations(Gateway(), draft, 0, charts, blocks, None, audit=audit)
    if choice == 'wrong':
        with pytest.raises(ValueError):
            run()
    elif choice != 'match':
        assert run() is None
    else:
        revised = run()
        assert revised.points[0].exhibit_ids == ['flow'] and revised.points[1] == draft.points[1]
        assert revised.points[0].judgment == draft.points[0].judgment and revised.points[0].source_block_ids == ['flows', 'terms']
        assert _bind(revised, charts, blocks, 3) and not audit['semantic_approval']
