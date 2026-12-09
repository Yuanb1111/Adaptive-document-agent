from types import SimpleNamespace

from adaptive_document_agent.agent.chart_wording_evidence import source_lines, update_bound_caption


def test_chart_lines_are_literal_and_owned_by_their_source_and_driver():
    driver=SimpleNamespace(proof_quotes=[
        SimpleNamespace(page=4,text='Heading\n  10  12'),
        SimpleNamespace(page=5,text='Unverified number')])
    assert source_lines(driver,2,{4:'Original Heading\n  10  12.',5:'Other page'})=={
        'd2.q0.l0':'Heading','d2.q0.l1':'10  12'}


def test_refresh_only_exact_old_caption_and_the_bound_rate_without_rewriting_copy():
    rows=[dict(period='FY2022',assurance='unknown'),dict(period='FY2023',assurance='unaudited')]
    rate='The calculated increase in Revenue was 10% from FY2022 to FY2023.'
    old='Calculated'+rate[len('The calculated'):]
    msg='Verify the position. FY2023 (unaudited) '+old
    assert update_bound_caption(msg,rows,{'r':rate})=='Verify the position. The figures for FY2023 are unaudited. '+rate
    for message in ['Verify the FY2023 (unaudited) estimate.',msg.replace('10%','20%'),
                    'Verify the position. FY2022 (unaudited).']:
        assert update_bound_caption(message,rows,{'r':rate})==message
