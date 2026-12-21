"""Local, per-field evidence for rejected exhibit copy, recorded before recovery."""
import json
import re

from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.services.llm.exceptions import LLMResponseError


def _locations(page, issue):
    word = issue.get('offending_direction')
    if not word or issue.get('target_component') != 'message':
        return []
    # BoundCopy appends display captions after the two narrative fields.
    # Map a validated span back to its field before falling back to text search.
    start, end = issue.get('claim_start'), issue.get('claim_end')
    if isinstance(start, int) and isinstance(end, int) and 0 <= start < end:
        offset = 0
        for field in ('judgment', 'qualification'):
            value = getattr(page, field)
            if offset <= start < end <= offset + len(value):
                if value[start-offset:end-offset].casefold() == word.casefold():
                    return [dict(field=field, start=start-offset, end=end-offset)]
            offset += len(value) + 1
        if start >= offset:
            return []
    pattern = re.compile(r'(?<!\w)' + re.escape(word) + r'(?!\w)', re.I)
    return [dict(field=field, start=m.start(), end=m.end())
            for field in ('judgment', 'qualification')
            for m in pattern.finditer(getattr(page, field))]


def record_rejection(gateway, result, authored, entries, catalog, source, failures, *, error=None, facts=None):
    """Report the validated span, or candidate locations if no span was bound."""
    records = []
    for page in authored.pages:
        ref = page.finding
        if ref not in failures:
            continue
        iid = entries[ref]['insight']['id']
        details = [dict(issue, locations=_locations(page, issue))
                   for issue in getattr(error, 'claim_details', {}).get(iid, ())]
        proof = {}
        for owner in (page, *page.drivers):
            for key in owner.passages:
                try:
                    number, start, stop = source._locate(key)
                except ValueError:
                    proof[key] = None
                else:
                    proof[key] = dict(page=number, start=start, end=stop)
        records.append(dict(finding=ref, insight_id=iid, problems=failures[ref], claims=details,
            fact_bindings=facts[ref].record() if facts and ref in facts else None,
            rejected_drivers=getattr(error, 'source_context_errors', {}).get(iid, []),
            submitted=page.model_dump(mode='json'), proof=proof,
            display={key: catalog[ref].get(key) for key in (
                'rows', 'companion_rows', 'printed_comparison', 'printed_rate', 'displayed_assurance',
                'driver_periods')}))
    strict = getattr(getattr(gateway, 'settings', None), 'stop_on_first_error', False)
    usage = getattr(gateway, 'usage', [])
    record = dict(stage='presentation', validation='exhibit_copy', calls_completed=len(usage),
                  last_operation=usage[-1].get('operation') if usage else None,
                  stop_on_first_error=strict, failures=records)
    result.validation_warnings.append(ValidationIssue(code='exhibit_copy_validation_failed',
        severity='error' if strict else 'warning', stage='presentation',
        message=json.dumps(record, ensure_ascii=False, default=str)))
    sink = getattr(gateway, 'record_validation_failure', None)
    if sink:
        sink(record)
    if strict:
        raise LLMResponseError('Exhibit copy rejected before recovery: ' +
                               '; '.join(f'{ref}: {reason}' for ref, reason in failures.items()))
