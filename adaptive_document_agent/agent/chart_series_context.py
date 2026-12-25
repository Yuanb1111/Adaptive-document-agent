"""Display eligible same-row interim observations separately from an annual exhibit."""
from collections import defaultdict
from decimal import Decimal
import re


def selected_rate(result, insight, primary):
    """Format the selected task's rate only when the native ledger reproduces it."""
    from math import isclose, isfinite
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog
    tasks = {t.id: t for t in result.analysis_plan}
    if insight.kind != 'calculated_result' or len(insight.result_ids) != 1:
        return None
    task = tasks.get(insight.result_ids[0])
    if task is None or task.analysis_type not in {'cagr', 'percentage_change'}:
        return None
    owners = [a for a in result.analysis_results if a.task_id == task.id]
    if len(owners) != 1 or set(owners[0].input_observation_ids) != set(primary):
        return None
    value = owners[0].result
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return None
    rows = [o for o in result.observations if o.id in primary]
    matches = [c for c in calculation_catalog(rows).values()
               if c['kind'] == task.analysis_type and c['unit'] == 'percent'
               and isclose(c['value'], value, rel_tol=1e-12, abs_tol=1e-12)]
    if len(matches) != 1:
        return None
    return _rate_sentence(result, rows, matches[0])


def available_chart_rates(result, primary):
    """Offer only calculated rates from the exhibit's original bound observations."""
    from adaptive_document_agent.services.presentation_evidence import calculation_catalog
    rows = [o for o in result.observations if o.id in primary]
    return dict(_rate_sentence(result, rows, calc) for calc in calculation_catalog(rows).values()
                if calc['kind'] in {'cagr', 'percentage_change'} and calc['unit'] == 'percent')


def _rate_sentence(result, rows, calc):
    first, last = calc['periods'][0], calc['periods'][-1]
    from adaptive_document_agent.services.presentation_labels import table_row_heading
    metric = table_row_heading(calc['metric'], rows, result.observations, separator=') (')
    if calc['kind'] == 'cagr':
        return calc['id'], f"Calculated CAGR for {metric} was {calc['display']} from {first} to {last}."
    amounts = {o.id: o.value for o in rows}
    change = amounts[calc['observation_ids'][-1]] - amounts[calc['observation_ids'][0]]
    label, display = 'percentage change', calc['display']
    # Ratios calculated on a negative base can have the opposite sign from
    # the movement of the plotted values. Keep those explicitly signed.
    if calc['value'] * change > 0:
        label = 'increase' if change > 0 else 'decrease'
        display = display.removeprefix('-')
    return calc['id'], f"The calculated {label} in {metric} was {display} from {first} to {last}."


def interim_matches(result, available, displayed):
    """Flag co-located matching cells for model review without inferring measure equivalence."""
    def key(o):
        return (o.table_id, o.period, o.entity, o.currency, o.unit, o.unit_scale, o.audited_status,
                o.raw_value, o.value)
    shown = {key(o) for o in result.observations if o.id in displayed and o.table_id and o.value is not None}
    return [o.id for o in result.observations if o.id in available and key(o) in shown]


def revised_counterpoints(published, edit, matching):
    """Only a new, explicit model selection can withdraw an overlapping printed cell."""
    if edit is None or 'counterpoint_rows' not in edit.model_fields_set:
        return list(published)
    kept = [row for row in published if row not in matching]
    return list(dict.fromkeys([*kept, *edit.counterpoint_rows]))


def review_companions(result, primary, source_rows, issue, page, displayed):
    """Offer exact same-table cells named in a review and preserve earlier published selections."""
    from adaptive_document_agent.services.presentation_labels import table_row_heading
    tables = {o.table_id for o in result.observations if o.id in primary and o.table_id}
    owners = {(o.table_id, o.metric_original) for o in result.observations if o.id in primary}
    eligible = {r['id']: r for r in source_rows if r['table_id'] in tables}
    mentions = set(re.findall(r'(?<![\w.])\d+(?:\.\d+)?(?!\w|\.\d)', str(issue).replace(',', '')))
    review_text = ' '.join(str(issue).casefold().split())
    candidates, published = {}, []
    for o in result.observations:
        if o.id not in eligible or o.id in primary or o.id in displayed or not o.period or o.anomaly_notes:
            continue
        rate_owner = o.dimensions.get('chart_reported_cagr')
        if rate_owner and (o.table_id, rate_owner) not in owners:
            continue
        raw = o.raw_value.strip('()% +-').replace(',', '')
        metric = ' '.join(o.metric_original.casefold().split())
        named = metric and re.search(r'(?<!\w)' + re.escape(metric) + r'(?!\w)', review_text)
        if raw not in mentions and not named and o.id not in page.companion_ids:
            continue
        value = _source_literal(eligible[o.id], o)
        if not value:
            continue
        label = table_row_heading(o.metric_original, [o], result.observations)
        status = f' ({o.audited_status})' if o.audited_status in {'audited', 'unaudited'} else ''
        # Chart-published and independently calculated rates can legitimately
        # differ after rounding. Bind the attribution to this individual cell.
        attribution = 'Reported ' if rate_owner else ''
        wording = f'{attribution}{label} — {o.period}{status}: {value}.'
        candidates[o.id] = wording
        if o.id in page.companion_ids and wording in page.message:
            published.append(o.id)
    return candidates, published


def _source_literal(row, observation):
    if row.get('amount_literal'):
        return row['amount_literal']
    # Monetary spellings have their own currency/scale guard. A plain
    # percentage or duration instead has to agree with its raw cell and unit.
    raw=observation.raw_value.strip()
    suffix={'percent':'%', 'days':' days'}.get(observation.unit)
    number=raw.removesuffix('%').strip() if suffix=='%' else raw
    if (not suffix or observation.currency or observation.unit_scale!=1
            or not re.fullmatch(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?',number)
            or observation.value is None or Decimal(number.replace(',',''))!=Decimal(str(observation.value))):
        return None
    return number+suffix


def companion_directions(result, selected):
    """Describe consecutive periods on the same model-selected source row."""
    from adaptive_document_agent.services.presentation_labels import table_row_heading
    from adaptive_document_agent.services.source_amount_literal import source_amount_literal
    groups = defaultdict(list)
    ids = set(selected)
    for o in result.observations:
        if (o.id not in ids or not o.table_id or o.row_id is None or o.anomaly_notes
                or o.dimensions.get('chart_reported_cagr') or o.unit not in {'currency', 'percent'}):
            continue
        literal = source_amount_literal(o) if o.unit == 'currency' else _source_literal({}, o)
        if not literal:
            continue
        period = re.fullmatch(r'(FY|(?:[1-9]|1[0-2])M)(\d{4})', o.period or '')
        if not period:
            continue
        address = (o.table_id, o.row_id, o.metric_original, o.entity, o.dimensions.get('column_role'),
                   tuple(sorted(o.category_dimensions.items())), period[1], o.unit, o.currency, o.unit_scale)
        groups[address].append((int(period[2]), o))
    captions = []
    for entries in groups.values():
        if len(entries) != 2:
            continue
        (a, first), (b, last) = sorted(entries, key=lambda row: row[0])
        if b != a + 1 or first.value == last.value:
            continue
        label = table_row_heading(first.metric_original, [first, last], result.observations)
        if first.unit == 'currency' and max(first.value, last.value) < 0:
            direction = 'became less negative' if last.value > first.value else 'became more negative'
        else:
            direction = 'increased' if last.value > first.value else 'decreased'
        captions.append(f'{label} {direction} from {first.period} to {last.period}.')
    return captions


def interim_comparison(result, primary, source_rows):
    rows = [o for o in result.observations if o.id in primary]
    if not rows or any(not re.fullmatch(r'FY\d{4}', o.period or '') for o in rows):
        return [], ''
    def address(o):
        return (o.table_id,o.row_id,o.metric_original,o.entity,o.currency,o.unit,o.unit_scale,
                o.dimensions.get('column_role'),tuple(sorted(o.category_dimensions.items())))
    owners = {address(o) for o in rows}
    if len(owners) != 1 or not rows[0].table_id or rows[0].row_id is None:
        return [], ''
    eligible = {r['id']:r for r in source_rows}
    groups = defaultdict(list)
    for o in result.observations:
        m = re.fullmatch(r'(\d{1,2})M(\d{4})',o.period or '')
        if (m and o.id in eligible and address(o) in owners and not o.anomaly_notes
                and _source_literal(eligible[o.id],o) is not None):
            groups[m[1]].append((int(m[2]),o))
    pairs = []
    for values in groups.values():
        values.sort(key=lambda pair:pair[0])
        latest_annual=max(int(o.period[2:]) for o in rows)
        if len(values)==1 and values[0][0]>latest_annual:
            pairs.append([values[0][1]])
        elif (len(values)>=2 and len({y for y,_ in values})==len(values) and
                values[-1][0]==values[-2][0]+1 and values[-1][0]>=latest_annual):
            pairs.append([values[-2][1],values[-1][1]])
    if len(pairs)!=1:
        return [], ''
    pair=pairs[0]
    amounts=[]
    for o in pair:
        status = f' ({o.audited_status})' if o.audited_status in {'unaudited','audited'} else ''
        amounts.append(f'{o.period}{status}: {_source_literal(eligible[o.id],o)}')
    from adaptive_document_agent.services.presentation_labels import table_row_heading
    label=table_row_heading(rows[0].metric_original, rows, result.observations)
    if len(pair) == 2 and getattr(result, 'document', None) and all(o.value is not None for o in pair):
        from adaptive_document_agent.validation.flow_date_notation import _column_closing
        pages = {p.page_number:p for p in result.document.pages}
        cache = {}
        ends = [_column_closing(o, int(o.period.split('M')[0]), o.period[-4:], pages, cache) for o in pair]
        if all(ends) and ends[0][5:] == ends[1][5:]:
            first, last = pair
            if last.value == first.value:
                move = 'was unchanged'
            elif max(first.value, last.value) < 0:
                move = 'became more negative' if last.value < first.value else 'became less negative'
            else:
                move = 'increased' if last.value > first.value else 'decreased'
            label += f' {move} from {first.period} to {last.period}'
    return [o.id for o in pair], f'{label} — ' + '; '.join(amounts) + '.'


def _compact_interim_direction(pair, observations, source_rows, result):
    """Bind a comparison to the two literal interim columns without inventing closing dates."""
    from adaptive_document_agent.services.source_amount_literal import source_amount_literal
    from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol
    items = {o.id: o for o in observations}
    if not set(pair) <= items.keys() or not getattr(result, 'document', None):
        return ''
    first, last = (items[k] for k in pair)
    amounts = {r['id']: r.get('amount_literal') for r in source_rows}
    for o in (first, last):
        if (o.value is None or o.value >= 0 or o.validation_status != 'valid'
                or not re.fullmatch(r'(?:[1-9]|1[0-2])M\d{4}', o.period or '')
                or o.period_type != 'interim_flow' or o.period_basis != o.period[:-4]
                or o.period_end or o.as_of_date or o.period_start or not o.column_id
                or not amounts.get(o.id) or source_amount_literal(o) != amounts[o.id]):
            return ''
    if first.value == last.value or first.column_id + 1 != last.column_id:
        return ''
    matches = [(p, t) for p in result.document.pages for t in p.tables
               if t.table_id == first.table_id and t.page == p.page_number]
    if len(matches) != 1:
        return ''
    page, table = matches[0]
    periods = table.column_periods[1:]
    if (not 0 <= first.row_id < len(table.rows) or not all(periods)
            or len(set(periods)) != len(periods)
            or ' '.join(periods) not in table.raw_header_lines
            or ' '.join(periods) not in [' '.join(line.split()) for line in page.text.splitlines()]):
        return ''
    row = table.rows[first.row_id]
    for o in (first, last):
        j = o.column_id
        if (row.page != page.page_number or row.alignment_status != 'resolved'
                or not 0 < j < min(map(len, (row.cells, table.headers, table.column_periods,
                                            table.column_currencies, table.column_scales)))
                or row.cells[j] != o.raw_value or table.column_periods[j] != o.period
                or table.column_scales[j] != o.unit_scale
                or normalize_currency_symbol(table.column_currencies[j]) != normalize_currency_symbol(o.currency)
                or not any(e.page == row.page and e.table_id == table.table_id and e.row_label == row.cells[0]
                           and e.column_label == table.headers[j] and e.text == o.raw_value for e in o.evidence)):
            return ''
    move = 'more' if last.value < first.value else 'less'
    return f' became {move} negative from {first.period} to {last.period}'


def reader_cash_use(message, observations, source_rows, result):
    """Show the magnitude of an explicitly named cash use while keeping both signed source cells."""
    if not result or not re.search(r'\bbecame (?:more|less) negative from | — (?:[1-9]|1[0-2])M\d{4}', message):
        return message
    groups = defaultdict(set)
    for row in observations:
        if (re.fullmatch(r'FY\d{4}', row.period or '') and row.currency
                and re.fullmatch(r'(?:net )?cash (?:used (?:in|for|by)|(?:generated )?from/\(used in\)) [\w -]+',
                                 row.metric_original, re.I)
                and row.unit == 'currency'):
            groups[row.table_id, row.row_id, row.metric_original].add(row.id)
    for ids in groups.values():
        pair, caption = interim_comparison(result, ids, source_rows)
        if len(pair) != 2 or not caption:
            continue
        if caption not in message:
            # Companion cells are printed individually before their separate direction sentence.
            lead, _, amounts = caption.partition(' — ')
            label = lead.partition(' became ')[0]
            cells = amounts.removesuffix('.').split('; ')
            if (len(cells) != 2 or lead + '.' not in message
                    or not all(label + ' — ' + cell + '.' in message for cell in cells)):
                continue
            caption = lead + '.'
        original = caption
        if ' became ' not in caption:
            direction = _compact_interim_direction(pair, observations, source_rows, result)
            if not direction:
                continue
            caption = caption.replace(' — ', direction + ' — ', 1)
        signed = re.match(r'(?P<metric>.+?) became (?P<direction>more|less) negative from ', caption)
        if signed:
            metric = re.sub(r' (?:generated )?from/\(used in\) ', ' used in ', signed['metric'], flags=re.I)
            direction = 'increased' if signed['direction'] == 'more' else 'decreased'
            start = 'The amount of ' + metric[:1].lower() + metric[1:] + ' ' + direction + ' from '
            message = message.replace(original, start + caption[signed.end():])
    return message
