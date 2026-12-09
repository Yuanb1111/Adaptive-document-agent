"""Reopen a reviewer's explicit physical source page for an existing qualitative finding."""
from hashlib import sha256

from .audit_source_layout import audit_source_page
from .retained_source_addendum import _located_pages


def review_page_numbers(result, reasons):
    existing = {p.page_number for p in result.document.pages if p.text.strip()}
    return set().union(*(_located_pages(reason, existing) for reason in reasons))


def extend_review_sources(result, sources, record):
    if not record or record.get('document_sha256') != result.document.sha256:
        return sources
    known = {p['page'] for p in sources}
    pages = record.get('page_hashes', {})
    extra = [audit_source_page(p) for p in result.document.pages if p.page_number not in known
             and str(p.page_number) in pages and sha256(p.text.encode()).hexdigest() == pages[str(p.page_number)]]
    return sorted([*sources, *extra], key=lambda p: p['page']) if extra else sources


def keep_used_review_pages(result, context, record, revised, located):
    known = {p['page'] for p in context['source_pages']}
    used = {q.page for owner, page in revised.items() for q in page.all_context_evidence
            if q.page in located[owner] and q.page not in known}
    if not used:
        return
    old = record.get('review_located_sources', {})
    hashes = {**(old.get('page_hashes', {}) if old.get('document_sha256') == result.document.sha256 else {}),
              **{str(p.page_number): sha256(p.text.encode()).hexdigest()
                 for p in result.document.pages if p.page_number in used}}
    source_record = dict(document_sha256=result.document.sha256, page_hashes=hashes)
    record['review_located_sources'] = source_record
    context['source_pages'] = extend_review_sources(result, context['source_pages'], source_record)
