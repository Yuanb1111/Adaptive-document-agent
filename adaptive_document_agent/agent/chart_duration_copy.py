"""Remove duplicate duration readings only when the exact source and displayed series agree."""
import re
from decimal import Decimal, InvalidOperation

from adaptive_document_agent.services.number_words import cardinal_claim_text
from adaptive_document_agent.services.source_quotes import normalize_quote

_YEAR = r'(?:19|20)\d{2}'
_MONTHS = r'(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|[1-9]|1[0-2])'
_PERIOD = rf'(?:(?:the )?first {_MONTHS} months of {_YEAR}|{_YEAR})'


def _period(label):
    if re.fullmatch(_YEAR, label):
        return 'FY' + label
    m = re.fullmatch(rf'(?:the )?first ({_MONTHS}) months of ({_YEAR})', label, re.I)
    return cardinal_claim_text(m[1].lower()) + 'M' + m[2]


def period_only_duration_comparisons(description, quotes, rows):
    """Preserve the model's subject, direction, time windows, attribution and conditions."""
    sources = [(q.page, normalize_quote(q.text).casefold()) for q in quotes]
    series = {}
    for row in rows:
        if (not row.table_id or row.row_id is None or row.value is None or row.anomaly_notes
                or row.validation_status != 'valid' or row.unit not in {'days','weeks','months','hours','years'}
                or row.unit_scale not in (None, 1) or not row.metric_original.strip()):
            continue
        key = (row.metric_original, row.unit, row.table_id, row.row_id, row.entity,
               row.dimensions.get('column_role'), tuple(sorted(row.category_dimensions.items())), row.unit_scale)
        series.setdefault(key, []).append(row)
    for metric, unit in sorted({(key[0], key[1]) for key in series}):
        groups = [values for key, values in series.items() if key[:2] == (metric, unit)]
        if len(groups) != 1:
            continue
        unit_re = re.escape(unit.rstrip('s')) + 's?'
        def endpoint(which):
            return rf'(?P<v{which}>\d+(?:\.\d+)?) {unit_re} in (?P<p{which}>{_PERIOD})'
        pattern = re.compile(rf'(?<![\w-])(?P<subject>{re.escape(metric)} (?P<verb>increased|decreased) from )'
                             + endpoint(1) + ' to ' + endpoint(2) + r'(?![\w-]|[.,]\d)', re.I)
        def replace(match):
            values = []
            for n in (1, 2):
                value, period = match[f'v{n}'], match[f'p{n}']
                owned = [r for r in groups[0] if r.period == _period(period) and r.raw_value.strip() == value]
                phrase = rf'(?<![.\w-]){re.escape(value)} {unit_re} in {re.escape(period.casefold())}(?!\w)'
                if len(owned) != 1 or not any(qp in {e.page for e in owned[0].evidence}
                        and re.search(phrase, proof, re.I) for qp, proof in sources):
                    return match[0]
                try:
                    reading = Decimal(value)
                    if Decimal(str(owned[0].value)) != reading:
                        return match[0]
                    values.append(reading)
                except InvalidOperation:
                    return match[0]
            if values[0] == values[1] or (values[1] > values[0]) != (match['verb'].lower() == 'increased'):
                return match[0]
            return match['subject'] + match['p1'] + ' to ' + match['p2']
        description = pattern.sub(replace, description)
    return description
