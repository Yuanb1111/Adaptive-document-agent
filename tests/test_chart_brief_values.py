from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.chart_brief_values import BoundBriefEdit, bind_edit, bound_edit_packet, drop_disputed_assurance
from adaptive_document_agent.models.executive_brief import ExecutiveBrief, BriefQuote


def test_numeric_substitutions_are_literal_and_bound_to_their_own_original_blocks():
    blocks={'p3_b1':dict(page=3,text='The prior margin was 42.6%, compared with 39.5% in the latest period.'),
            'p4_b2':dict(page=4,text='Management attributed the change to contract mix.')}
    previous=ExecutiveBrief(items=[dict(label='Margins',text='Check the change.',evidence=[BriefQuote(**blocks['p3_b1'])])])
    available, options, _=bound_edit_packet(SimpleNamespace(observations=[]),blocks,previous,{0:['Consider p4_b2.']})
    index={v['text']:k for k,v in options.items()}
    copy=f"Margin changed from <{index['42.6%']}> to <{index['39.5%']}>."
    item=BoundBriefEdit(label='Margins',body=copy,proof_ids=['p4_b2'])
    bound=bind_edit(item,available,options)
    assert bound.text=='Margin changed from 42.6% to 39.5%.'
    assert [q.page for q in bound.evidence]==[4,3]
    with pytest.raises(ValueError):
        bind_edit(item.model_copy(update={'body':'Margin reached 69%.'}),available,options)
    with pytest.raises(ValueError):
        bind_edit(item.model_copy(update={'body':'Margin reached <v99999>.'}),available,options)


def test_original_currency_scale_and_percent_render_once():
    blocks={'p2_b1':dict(page=2,text='Monthly cash burn was RMB4.3 million, gross margin was 55.5%.')}
    options={'v1':dict(text='RMB4.3 million',ref='p2_b1'), 'v2':dict(text='55.5%',ref='p2_b1')}
    edit=BoundBriefEdit(label='Cash use',body='Burn was RMB<v1> million and margin was <v2>%.',proof_ids=['p2_b1'])
    assert bind_edit(edit,blocks,options).text=='Burn was RMB4.3 million and margin was 55.5%.'
    echoed=edit.model_copy(update={'body':'Burn was RMB4.3<v1> million and margin was 55.5%<v2>.',
        'comparison_table':None})
    assert bind_edit(echoed,blocks,options).text=='Burn was RMB4.3 million and margin was 55.5%.'
    table=BoundBriefEdit(label='Selected facts',body='Compare the original disclosures.',proof_ids=['p2_b1'],
        comparison_table={'headers':['Measure','Disclosure'],
                          'rows':[['Monthly burn','RMB4.3 million<v1>'],['Margin','<v2>%']]})
    assert bind_edit(table,blocks,options).comparison_table.rows==[['Monthly burn','RMB4.3 million'],['Margin','55.5%']]


def test_two_token_references_can_support_one_displayed_year():
    blocks={'p1':dict(page=1,text='Revenue in 2024 follows.'),'p2':dict(page=2,text='Costs in 2024 follow.')}
    options={'v1':dict(text='2024',ref='p1'),'v2':dict(text='2024',ref='p2')}
    edit=BoundBriefEdit(label='Period',body='Revenue and costs in 2024<v1><v2>.',proof_ids=['p1'])
    actual=bind_edit(edit,blocks,options)
    assert actual.text=='Revenue and costs in 2024.' and [q.page for q in actual.evidence]==[1,2]


def test_preserve_figures_when_only_parenthetic_assurance_is_disputed():
    item=ExecutiveBrief(items=[dict(label='Losses',text='The loss widened (RMB in thousands; unaudited).',
        evidence=[dict(page=3,text='Loss figures for the two periods.')])]).items[0]
    revised=drop_disputed_assurance(item,['Assurance references do not support the declared status.'])
    assert revised.text=='The loss widened (RMB in thousands).'
    assert revised.evidence==item.evidence
    assert drop_disputed_assurance(item,['Unaudited status is unsupported.','The loss direction is wrong.']) is None
