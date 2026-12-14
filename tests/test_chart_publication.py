from types import SimpleNamespace

from adaptive_document_agent.agent.chart_publication import distinct_table_rows, reader_balance, reader_periods


def test_following_reporting_verbs_get_the_same_publisher_subject_once():
    from adaptive_document_agent.agent.chart_comparison_copy import complete_reporting_subjects
    driver = SimpleNamespace(description='Reports sales. Reports net costs. Reports that output fell.')
    source = 'For FY2023, the source reports sales. Reports net costs. Reports that output fell.'
    expected = 'For FY2023, the source reports sales. The source reports net costs. The source reports that output fell.'
    unchanged = ['The source states, “Reports sales. Reports net costs. Reports that output fell.”',
                 'The source reports sales. Reports net assets. Reports that output fell.',
                 'The source reports sales. Reports are on file.']
    result = complete_reporting_subjects([source, *unchanged], [driver])
    assert result == [expected, *unchanged]
    assert complete_reporting_subjects(result, [driver]) == result
    assert complete_reporting_subjects([source], []) == [source]


def test_reporting_subject_preserves_amounts_qualification_and_original_punctuation():
    from adaptive_document_agent.agent.chart_comparison_copy import complete_reporting_subjects
    driver = SimpleNamespace(description='Presents a reconciliation. Reports that costs fell 2.3% in Q2; Q2 is unaudited.')
    text = 'Reconciliation — The source presents a reconciliation. Reports that costs fell 2.3% in Q2; Q2 is unaudited.'
    assert complete_reporting_subjects([text],[driver]) == [text.replace('. Reports ','. The source reports ')]


def test_redundant_annual_heading_requires_the_same_topic_and_all_explicit_years():
    from adaptive_document_agent.agent.chart_comparison_copy import remove_repeated_annual_prefix
    labels = ['Service costs, FY2022–FY2024', 'FY2022–FY2024 contracts revenue adjustment']
    drivers = [SimpleNamespace(scope=s) for s in labels]
    bodies = ['service costs for FY2022, FY2023 and FY2024. Evidence is limited.',
              'that the revenue adjustment for new contracts was positive in FY2022 and FY2023 and negative in FY2024.']
    lines = [f'For {label}, the source reports {body}' for label, body in zip(labels, bodies)]
    assert remove_repeated_annual_prefix(lines, drivers) == ['The source reports '+body for body in bodies]
    for bad in [lines[0].replace('FY2023', 'FY2021'), lines[0].replace(', FY2023', ''),
                lines[0].replace('service costs', 'staff costs'), lines[1].replace('new contracts', 'new orders'),
                lines[1].replace('FY2024.', 'FY2023.'), lines[0].replace('reports', 'disputes')]:
        assert remove_repeated_annual_prefix([bad], drivers) == [bad]
    assert remove_repeated_annual_prefix(lines, []) == lines


def test_author_owned_periods_and_compound_subjects_survive_chart_publication():
    from adaptive_document_agent.agent.chart_comparison_copy import source_owned_chart_sentences
    period = SimpleNamespace(scope='Year ended June 30, 2021; year ended June 30, 2022',
        description='The activity summary reports growth for the years ended June 30, 2021 and 2022.')
    topic = SimpleNamespace(scope='Activity measures',
        description='The activity summary presents deliveries separately from orders.')
    raw = ['For Year ended June 30, 2021; year ended June 30, 2022, the activity summary reports '
           'growth for the years ended 2021-06-30, 2022-06-30.',
           'Activity measures — The source the activity summary presents deliveries separately from orders.']
    expected = ['For the year ended June 30, 2021 and the year ended June 30, 2022, the activity summary '
                'reports growth for the years ended June 30, 2021 and 2022.',
                'Activity measures — The activity summary presents deliveries separately from orders.']
    assert source_owned_chart_sentences(raw, [period, topic]) == expected
    assert source_owned_chart_sentences(expected, [period, topic]) == expected
    foreign = ['Sales for the years ended 2021-06-30, 2022-06-30, 2023-06-30.',
               'Sales for the years ended 2021-06-30, 2022-12-31.',
               'Activity measures — The source the other table presents forecasts.']
    assert source_owned_chart_sentences(foreign, [period, topic]) == foreign


def test_named_topic_keeps_one_bound_speaker_and_exact_plan_window():
    from adaptive_document_agent.agent.chart_comparison_copy import published_driver_scopes
    desc = 'The prospectus presents the schedule as an estimate.'
    topic = SimpleNamespace(scope='Implementation plan for R&D', description=desc)
    dated = SimpleNamespace(scope='2025 to 2029 implementation plan', description=desc)
    first = 'For Implementation plan for R&D, the source the prospectus presents the schedule as an estimate.'
    second = 'For 2025–2029 implementation plan, the prospectus presents the schedule as an estimate.'
    expected = ['Implementation plan for R&D — '+desc, '2025–2029 implementation plan — '+desc]
    assert published_driver_scopes([first, second],[topic, dated]) == expected
    assert published_driver_scopes(expected,[topic, dated]) == expected
    assert published_driver_scopes([second.replace('2029','2031')],[dated]) == [second.replace('2029','2031')]
    assert published_driver_scopes([second],[dated], previous=True) == [second]


def test_aggregate_evidence_points_to_owned_passages_with_explicit_grouping():
    from adaptive_document_agent.agent.chart_wording_evidence import aggregate_passages
    passages = {'p1': 'a decrease in the total\nof deposits, cash and receivables',
                'p2': 'an increase in deposits and a decrease in receivables',
                'p3': 'no movement in the combined value of two facilities'}
    assert aggregate_passages(passages) == ['p1','p3']


def test_dated_scopes_inside_assembled_chart_bullets_keep_each_endpoint():
    from adaptive_document_agent.agent.chart_comparison_copy import reader_comparisons
    raw = ('For Years ended 2022-12-31, 2023-12-31, 2024-12-31, the source reports a change. '
           'For As of 2025-08-31, the source reports subsequent settlement.')
    fixed = raw.replace('For Years ended', 'For the years ended').replace('For As of', 'As of')
    assert reader_comparisons(raw) == reader_comparisons(fixed) == fixed
    assert reader_comparisons(raw, named_periods=False) == raw
    shared = 'For Years ended December 31, 2022, 2023 and 2024, the source reports a change.'
    assert reader_comparisons(shared) == shared.replace('For Years', 'For the years')
    ordinary = 'Cash — Frozen for years ended on different dates.'
    assert reader_comparisons(ordinary) == ordinary


def test_source_and_renderer_must_repeat_the_exact_same_annual_list_to_collapse_it():
    from adaptive_document_agent.agent.chart_comparison_copy import reader_comparisons
    dates = '2022-12-31, 2023-12-31, 2024-12-31'
    text = f'For the years ended {dates}, the source reports that for the years ended {dates}, cash use fell.'
    assert reader_comparisons(text) == (
        'For the years ended December 31, 2022, December 31, 2023 and December 31, 2024, the source reports that cash use fell.')
    changed = text.replace('2024-12-31, cash use', '2024-06-30, cash use')
    assert reader_comparisons(changed) == changed
    assert reader_comparisons(text, named_periods=False) == text


def test_attributed_table_lists_and_named_flow_windows_keep_speaker_and_endpoint():
    from adaptive_document_agent.agent.chart_comparison_copy import display_driver_scopes, spell_explicit_flow_dates
    topic = SimpleNamespace(scope='Liquidity and capital resources')
    lines = ['For Year ended 2023-12-31; year ended 2024-12-31, the table reports a decrease.',
             'For Five months ended May 31, 2024 and five months ended 2025-05-31, the source reports an outflow.',
             'For Liquidity and capital resources, the company says funding is needed.']
    actual = [spell_explicit_flow_dates(line) for line in display_driver_scopes(lines,[topic])]
    assert actual == ['For the year ended December 31, 2023 and the year ended December 31, 2024, the table reports a decrease.',
                      'For the five months ended May 31, 2024 and the five months ended May 31, 2025, the source reports an outflow.',
                      'Liquidity and capital resources — The company says funding is needed.']
    assert spell_explicit_flow_dates('As of 2025-05-31, the balance fell.') == 'As of 2025-05-31, the balance fell.'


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


def test_original_as_of_paragraph_retains_the_published_preamble():
    from adaptive_document_agent.agent.chart_publication import original_period_paragraphs, reader_copy
    paragraph = 'For As of 2022-03-31 to 2023-03-31, the source describes the balances.'
    assert original_period_paragraphs([paragraph], [], [], None) == [paragraph]
    assert reader_copy('Review the balances.', [paragraph], [], [], [])[1] == [
        'From 2022-03-31 to 2023-03-31, the source describes the balances.']


def test_attribution_preserves_the_subject_of_a_reported_movement():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_comparison_copy import source_owned_chart_sentences
    driver = SimpleNamespace(description='The closing balance rose in the period.')
    original = 'Cash — The source the closing balance rose in the period.'
    unrelated = 'Cash — The source the balance fell in the period.'
    assert source_owned_chart_sentences([original, unrelated], [driver]) == [
        'Cash — The source reports that the closing balance rose in the period.', unrelated]


def test_publication_preserves_a_named_speaker_and_the_subject_of_a_composition_statement():
    from types import SimpleNamespace
    from adaptive_document_agent.agent.chart_comparison_copy import source_owned_chart_sentences
    confirmation = 'The Directors confirmed compliance throughout the review period.'
    composition = 'The composition includes inventory and cash, with different liquidity.'
    drivers = [SimpleNamespace(scope='Review period', description=confirmation),
               SimpleNamespace(scope='Asset composition', description=composition)]
    raw = ['During the review period, the source the Directors confirmed compliance throughout the review period.',
           'Asset composition — The source the composition includes inventory and cash, with different liquidity.']
    expected = ['During the review period, the Directors confirmed compliance throughout the review period.',
                'Asset composition — The source reports that the composition includes inventory and cash, with different liquidity.']
    assert source_owned_chart_sentences(raw, drivers) == expected
    assert source_owned_chart_sentences(expected, drivers) == expected
