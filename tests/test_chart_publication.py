from types import SimpleNamespace

from adaptive_document_agent.agent.chart_publication import distinct_table_rows, reader_balance, reader_periods


def test_separate_reporting_predicate_retains_subject_without_changing_source_nouns():
    from adaptive_document_agent.agent.chart_publication import complete_attribution
    text = 'For sales, the source reports stable demand. Attributes the increase primarily to new stores.'
    assert complete_attribution(text) == text.replace('. Attributes', '. The source attributes')
    assert complete_attribution('Attributes the increase to timing.') == 'Attributes the increase to timing.'
    other = 'For sales, the source reports higher volume. Attributes vary by category.'
    assert complete_attribution(other) == other



def test_scope_prefix_and_repeated_direction_preserve_literal_dates():
    from adaptive_document_agent.agent.chart_comparison_copy import reader_comparisons
    for raw, expected in [
        ('For From 2023-03-31 through 2024-03-31', 'From 2023-03-31 through 2024-03-31'),
        ('For As of 2023-03-31 to As of 2024-03-31', 'From 2023-03-31 to 2024-03-31'),
        ('For As of 2023-03-31', 'As of 2023-03-31'),
        ('For Year ended March 31, 2022 to year ended March 31, 2023',
         'From the year ended March 31, 2022 to the year ended March 31, 2023'),
        ('For Five months ended 2023-05-31', 'For the five months ended 2023-05-31'),
        ('For Income from operations', 'For Income from operations'),
        ('For Track Record Period', 'During the Track Record Period'),
    ]:
        tail = ', the source reports activity.'
        assert reader_comparisons(raw + tail) == reader_comparisons(expected + tail) == expected + tail
    text = ('The source reports that costs decreased from the year ended March 31, 2022 to the year ended '
            'March 31, 2023, and further decreased to the year ended March 31, 2024.')
    expected = text.replace('further decreased to', 'further decreased from the year ended March 31, 2023 to')
    assert reader_comparisons(text) == reader_comparisons(expected) == expected
    previous = 'For Track Record Period, the source reports activity.'
    assert reader_comparisons(previous, named_periods=False) == previous
    for bad in [text.replace('March 31, 2024', 'March 30, 2024'), text.replace('2024', '2021'),
                text.replace('further decreased', 'increased'), text.replace('2023', '2022')]:
        assert reader_comparisons(bad) == bad


def observation(table, period, raw, *, category=False, currency='USD'):
    label='Trade receivables'
    dimensions=dict(category=label) if category else dict(section='Current assets')
    return SimpleNamespace(id=f'{table}/{period}', effective_table_id=table, row_id=0, period=period,
        raw_value=raw, value=float(raw), metric_original='Current assets' if category else label,
        entity='Group', unit='currency', currency=currency, raw_unit='thousands', unit_scale=1000,
        audited_status='unknown', category_dimensions={'category':label} if category else {},
        dimensions=dimensions, evidence=[SimpleNamespace(table_id=table,row_label=label)])


def test_only_a_strictly_covering_table_can_replace_a_complete_equivalent_series():
    years=['2021-12-31','2022-12-31','2023-12-31']
    first=[observation('A',y,str(i+2),category=True) for i,y in enumerate(years[:2])]
    second=[observation('B',y,str(i+2)) for i,y in enumerate(years)]
    assert distinct_table_rows(first+second)==[o.id for o in second]
    assert len(distinct_table_rows(first+second[:2]))==4
    for attr,other in [('raw_value','999'),('currency','EUR'),('audited_status','audited'),('entity','Parent')]:
        original=getattr(second[0],attr)
        setattr(second[0],attr,other)
        assert len(distinct_table_rows(first+second))==5
        setattr(second[0],attr,original)
    second[0].dimensions['section']='Non-current assets'
    assert len(distinct_table_rows(first+second))==5


def test_reader_windows_require_the_same_duration_and_physical_date():
    driver=SimpleNamespace(proof_quotes=[SimpleNamespace(text='In the six months ended June 30, 2024, sales fell.')])
    copy='Six months ended 2024-06-30 and nine months ended 2024-06-30. At 2024-06-30.'
    assert reader_periods(copy,[driver])=='Six months ended June 30, 2024 and nine months ended 2024-06-30. At 2024-06-30.'
    assert reader_periods(copy,[])==copy


def test_display_driver_scopes_preserves_each_window_and_the_bound_topic_verbatim():
    from adaptive_document_agent.agent.chart_comparison_copy import display_driver_scopes
    tail = ', the source reports activity.'
    years = ['Year ended December 31, 2022', 'year ended December 31, 2023', 'year ended December 31, 2024']
    cases = [
        ('For ' + '; '.join(years), 'For the year ended December 31, 2022, the year ended December 31, 2023, and the year ended December 31, 2024'),
        ('For Five months ended May 31, 2024; five months ended May 31, 2025',
         'For the five months ended May 31, 2024 and the five months ended May 31, 2025'),
        ('As of 2024-03-31; as at 2024-09-30', 'For the reporting dates 2024-03-31 and 2024-09-30'),
        ('For Upon Listing', 'Upon Listing'),
    ]
    drivers = [SimpleNamespace(scope='Upon Listing'), SimpleNamespace(scope='The ABC market')]
    incoming = [prefix + tail for prefix,_ in cases] + ['For The ABC market' + tail]
    expected = [prefix + tail for _,prefix in cases] + ['The ABC market — The source reports activity.']
    assert display_driver_scopes(incoming, drivers) == display_driver_scopes(expected, drivers) == expected
    unchanged = ['For An unrelated heading' + tail, 'For complex qualifications' + tail,
                 'For Year ended May 31, 2024; restated' + tail,
                 'As of 2024-02-30; as of 2024-03-31' + tail,
                 'As of 2024-01-31; as of 2024-03-31 (unaudited)' + tail,
                 'For The ABC market, management disagreed.']
    assert display_driver_scopes(unchanged, drivers) == unchanged


def test_reader_balance_binds_only_one_dated_amount_and_its_actual_assurance():
    o=observation('A','2024-06-30','90');o.audited_status='unaudited'
    source=[dict(id=o.id,amount_literal='USD 90 thousand')]
    text='Check collections. 2024-06-30 (unaudited).'
    expected = 'Check collections. Trade receivables: USD 90 thousand as of 2024-06-30 (unaudited).'
    assert reader_balance(text,[o],source)==expected
    old = 'Check collections. Trade receivables as of 2024-06-30 (unaudited): USD 90 thousand.'
    assert reader_balance(old,[o],source)==expected
    assert reader_balance(text,[o],source,legacy_order=True)==old
    assert reader_balance(expected,[o],source)==expected
    assert reader_balance(old.replace('USD 90', 'USD 91'),[o],source)==old.replace('USD 90', 'USD 91')
    assert reader_balance(text,[o,o],source)==text
    assert reader_balance(text,[o],[])==text
    o.audited_status='unknown'
    assert reader_balance(text,[o],source)==text
    exact = 'Check collections. Trade receivables — 2024-06-30: USD 90 thousand.'
    assert reader_balance(exact,[o],source) == 'Check collections. Trade receivables — USD 90 thousand as of June 30, 2024.'
    assert reader_balance(exact.replace('90', '91'),[o],source) == exact.replace('90', '91')


def test_balance_after_another_columns_assurance_preserves_both_dates():
    earlier = observation('A','2023-12-31','90')
    latest = observation('B','2024-10-31','30')
    latest.audited_status = 'unaudited'
    earlier.audited_status = 'unknown'
    source = [dict(id=earlier.id,amount_literal='USD 90 thousand')]
    text = 'Monitor collections. 2024-10-31 (unaudited) Trade receivables — 2023-12-31: USD 90 thousand.'
    expected = 'Monitor collections. 2024-10-31 (unaudited). Trade receivables — USD 90 thousand as of December 31, 2023.'
    assert reader_balance(text,[earlier,latest],source) == expected
    assert reader_balance(text,[earlier],source) == text
