from types import SimpleNamespace

from adaptive_document_agent.agent.source_table_windows import mask_cited_table_windows
from adaptive_document_agent.models.executive_brief import BriefQuote


def test_as_of_comparison_uses_both_cited_headings_and_correct_month_in_each_column():
    header = '          As of December 31,                As of\n                                            February 28,'
    years = '      2023        2024        2025              2026'
    table = SimpleNamespace(raw_header_lines=[*header.splitlines(), years],
                            column_periods=[None, '2023-12-31', '2024-12-31', '2025-12-31', '2026-02-28'])
    page = SimpleNamespace(page_number=1, text=header+'\n'+years, tables=[table])
    proof = [BriefQuote(page=1, text=page.text)]
    valid = 'The balance changed from December 31, 2025 to February 28, 2026.'
    assert mask_cited_table_windows(valid, proof, [page]) == 'The balance changed  .'
    wrong = valid.replace('February 28', 'December 31')
    assert mask_cited_table_windows(wrong, proof, [page]) == wrong
    assert mask_cited_table_windows(valid, [BriefQuote(page=1, text=years)], [page]) == valid
    table.column_periods[-1] = '2026-01-28'
    assert mask_cited_table_windows(valid, proof, [page]) == valid


def test_adjacent_physical_headers_bind_the_exact_column_window_only():
    header = '                                               Five months\n' \
             '         Year ended December 31,               ended May 31,'
    years = '      2022          2023          2024             2025'
    table = SimpleNamespace(raw_header_lines=[*header.splitlines(), years],
                            column_periods=[None, 'FY2022', 'FY2023', 'FY2024', '5M2025'])
    page = SimpleNamespace(page_number=1, text=header + '\n\n' + years, tables=[table])
    quotes = [BriefQuote(page=1, text=t.strip()) for t in [header, years]]
    valid = 'from the year ended December 31, 2024 to the five months ended May 31, 2025'
    compact = 'from FY2022 to FY2024 and 5M2025'
    assert not any(c.isdigit() for c in mask_cited_table_windows(compact, quotes, [page]))
    for unsupported in ('FY2025', '6M2025', '5M2022', 'FY2024E', 'FY2021'):
        assert mask_cited_table_windows(unsupported, quotes, [page]) == unsupported
    assert mask_cited_table_windows(compact, quotes[1:], [page]) == compact
    assert not any(c.isdigit() for c in mask_cited_table_windows(valid, quotes, [page]))
    combined = BriefQuote(page=1, text=header.strip() + '\n\n' + years + '\n(unaudited)')
    assert not any(c.isdigit() for c in mask_cited_table_windows(valid, [combined], [page]))
    enumerated = 'years ended December 31, 2022, 2023 and 2024; five months ended May 31, 2025'
    assert not any(c.isdigit() for c in mask_cited_table_windows(enumerated, quotes, [page]))
    assert '2021' in mask_cited_table_windows(enumerated.replace('2023', '2021'), quotes, [page])
    assert '2023 units' in mask_cited_table_windows('year ended December 31, 2022 and 2023 units', quotes, [page])
    for wrong in ['the five months ended May 31, 2024', 'the six months ended May 31, 2025',
                  'the year ended May 31, 2025', 'the year ended December 30, 2024',
                  'May 31, 2025', '2025 items']:
        assert mask_cited_table_windows(wrong, quotes, [page]) == wrong
    for incomplete in [quotes[:1], quotes[1:], [quotes[0], quotes[1].model_copy(update={'page': 2})]]:
        assert mask_cited_table_windows(valid, incomplete, [page]) == valid
    table.column_periods[-1] = 'FY2025'
    assert mask_cited_table_windows(valid, quotes, [page]) == valid


def test_cited_day_first_income_and_balance_headers_require_matching_table_periods():
    years = '                       2023        2024        2025'
    for caption, periods, wording in [
        ('Year ended 31 December', ['FY2023', 'FY2024', 'FY2025'], 'Year ended December 31, 2023, 2024 and 2025'),
        ('As at 31 December', [f'31 Dec {y}' for y in (2023,2024,2025)], 'As at 31 December, 2023, 2024 and 2025')]:
        header = '         Notes                    ' + caption
        table = SimpleNamespace(raw_header_lines=[header, years], column_periods=[None,*periods])
        page = SimpleNamespace(page_number=1, text=header+'\n'+years, tables=[table])
        quotes = [BriefQuote(page=1,text=line.strip()) for line in (header,years)]
        assert not mask_cited_table_windows(wording,quotes,[page]).strip()
        unsupported = wording.replace('2024','2020')
        assert mask_cited_table_windows(unsupported,quotes,[page]) == unsupported
        table.column_periods[-1] = '2025-01-01'
        assert mask_cited_table_windows(wording,quotes,[page]) == wording


def test_standalone_annual_caption_must_touch_both_stored_header_tiers():
    header='               Year ended December 31,'
    years='         2021          2022          2023'
    units='     Amount   %     Amount   %     Amount   %'
    table=SimpleNamespace(raw_header_lines=[years,units],column_periods=[None,'2021','2022','2022','2023','2023'])
    page=SimpleNamespace(page_number=1,text='\n'.join([header,years,units]),tables=[table])
    quotes=[BriefQuote(page=1,text=line.strip()) for line in (header,years)]
    text='Year ended December 31, 2021, 2022 and 2023'
    assert not mask_cited_table_windows(text,quotes,[page]).strip()
    table.raw_header_lines=[years,'A different table']
    assert mask_cited_table_windows(text,quotes,[page])==text
