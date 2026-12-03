"""Addressable, verbatim passages from the physical pages selected for supplementary review."""
import json
import re
from hashlib import sha256


CONTRACT = 'supplementary-source-appendix-v1'


def source_passages(result):
    coverage = result.profile.source_coverage
    selected = {number for check in coverage.checks_by_review_id().values() for number in check.pages}
    passages = {}
    for page in result.document.pages:
        if page.page_number not in selected:
            continue
        raw = page.text
        start = 0
        ordinal = 1
        while start < len(raw):
            end = min(start + 740, len(raw))
            if end < len(raw) and raw[end:].strip():
                window = raw[start:end]
                for pattern in (r'\n\s*\n', r'[.!?。！？](?:\s+|$)', r'\s+'):
                    breaks = [m.end() for m in re.finditer(pattern, window) if m.end() >= 300]
                    if breaks:
                        end = start + breaks[-1]
                        break
            if len(raw[end:].strip()) < 8:
                end = len(raw)
            passages[f'P{page.page_number}.{ordinal}'] = dict(page=page.page_number, start=start,
                end=end, text=raw[start:end])
            start = end
            ordinal += 1
    if {p['page'] for p in passages.values() if p['text'].strip()} != selected:
        raise ValueError('A supplementary appendix page is missing its original text.')
    return passages


def appendix_digest(result, passages, bindings):
    payload = [CONTRACT, result.document.sha256, passages, bindings]
    return sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def verified_appendix(result, audit):
    passages = source_passages(result)
    bindings = audit['appendix']['bindings']
    if audit['appendix']['digest'] != appendix_digest(result, passages, bindings):
        raise ValueError('Supplementary appendix differs from its reviewed evidence or bindings.')
    return passages, bindings
