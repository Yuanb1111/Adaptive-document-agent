"""Provider-independent compilation, resumable review boundary and isolated QA preview."""
from contextlib import contextmanager
from contextvars import ContextVar

from .decision_coverage import coverage_locations, disclosure_locations
from .decision_evidence import budget_for, check_plan, digest, fingerprint, require_review, validate_record
from .decision_layout import editorial_fields, ensure_comparison, paginate_narratives, replace_copy
from .decision_references import materialize, points, TOKEN
from .decision_review import audit_plan, check_links
from .decision_passages import bind_passages
from .decision_scope import require_checks, revision_scope


def source_pages(result):
    return {p.page_number:' '.join(p.text.split()) for p in result.document.pages if p.text.strip()}


def _fit(draft, by_id, fit, result, pages):
    pending = {k:v for k, _, _, v in editorial_fields(draft)}
    if not pending:
        return []
    if not fit:
        raise ValueError('Unresolved native copy overflow: ' + ', '.join(pending))
    # Send only measured fields. A protected value is one indivisible reference.
    paths = {f'pages.{i}.points.{j}.text':p for i,page in enumerate(draft.pages)
             for j,p in enumerate(getattr(page,'points',())) if id(p) in by_id}
    for key, item in pending.items():
        if key in paths:
            item['template'] = by_id[id(paths[key])]
    edits = fit(pending)
    from .decision_evidence import quoted_figures
    from .decision_references import expand, reference_book
    for edit in edits.edits:
        if edit.field in paths:
            point = paths[edit.field]
            template = by_id[id(point)]
            if TOKEN.findall(template) != TOKEN.findall(edit.text):
                raise ValueError('Fitting changed an evidence reference.')
            by_id[id(point)] = edit.text
            cited = set(point.context_pages)
            book = reference_book(quoted_figures(result, cited), {n:pages[n] for n in cited},calendar_refs=True)
            edit.text, _, _ = expand(edit.text, cited, book, strict=True)
    replace_copy(draft, edits)
    require_fit(draft)
    return sorted(pending)


def require_fit(draft):
    failures = [key for key,*_ in editorial_fields(draft)]
    if failures:
        raise ValueError('Unresolved native copy overflow: ' + ', '.join(failures))


def compile_record(result, proposal, rows, refs, *, focus=None, legacy=False, fitted=None,
                   fit=None, reused=False, revision=None):
    """Only copy/layout can change here. No model selection, retries or implicit approval."""
    pages = source_pages(result)
    refs = set(refs)
    if not refs <= pages.keys() or (focus and (not focus.relevant or not set(focus.pages)<=refs)):
        raise ValueError('Cannot compile an unsupported scope or a missing source page.')
    budget = budget_for(result)
    draft = proposal.model_copy(deep=True)
    check_links(draft,bind=True,strict=bool(getattr(focus,'topics',None)))
    if not legacy:
        ensure_comparison(draft,rows)
    if fitted is not None:
        if not legacy:
            raise ValueError('Archived edits require an archived draft.')
        replace_copy(draft, fitted, standard_only=True)
    by_id = materialize(result, draft, rows, pages, legacy=legacy)
    draft, continuations = paginate_narratives(draft, budget['authorable_pages'])
    def checked():
        templates = {key:by_id[id(p)] for key,p in points(draft) if id(p) in by_id}
        bindings = check_plan(result, draft, rows, refs, templates=templates, strict_ids=not legacy)
        locations = coverage_locations(focus, draft, rows, pages, bindings) if focus else []
        return templates, bindings, locations
    templates, bindings, locations = checked()
    fields = _fit(draft, by_id, fit, result, pages)
    if fields:
        templates, bindings, locations = checked()
    used = refs | {p for x in draft.exhibits for m in x.measures for p in rows[m.series].pages}
    used.update(cell['page'] for binding in bindings.values() for cell in binding['cells'])
    if not used <= pages.keys():
        raise ValueError('A selected financial exhibit lacks its original source page.')
    scope = focus.model_dump() if focus else None
    passages = bind_passages(result,focus,draft,templates)
    record = dict(draft=draft.model_dump(), review=None, pages=sorted(used),
                  strict_ids=not legacy, templates=templates, page_budget=budget,
                  total_limit=budget['total'], source_sha256=result.document.sha256,
                  reused_candidate=reused, fitted_fields=fields if not fitted else [e.field for e in fitted.edits],
                  continuation_offsets=continuations, numeric_bindings=bindings)
    if passages:
        record['qualitative_bindings'] = passages
    if focus:
        record.update(focus=scope, coverage_locations=locations)
        if getattr(focus,'disclosures',None):
            record['disclosure_locations'] = disclosure_locations(focus,draft,bindings,passages,rows=rows,pages=used)
        if getattr(focus,'topics',None):
            record['audit'] = audit_plan(result,draft,focus,record,rows)
    if revision is not None:
        previous, review, patch = revision
        record['review_scope'] = revision_scope(previous, record, review, patch, rows)
        require_checks(record, None)
    record['fingerprint'] = fingerprint(result, draft, rows, used, None, continuations, scope, bindings,
                                        passages, record.get('review_scope'))
    return dict(version=1, state='awaiting_review', record=record, checksum=digest(record))


def restore(result, checkpoint):
    record = checkpoint['record']
    if (checkpoint['version'] != 1 or checkpoint['state'] != 'awaiting_review'
            or record.get('review') is not None or record['source_sha256'] != result.document.sha256
            or record['page_budget'] != budget_for(result) or digest(record) != checkpoint['checksum']):
        raise ValueError('Stale or altered decision checkpoint.')
    draft, rows = validate_record(result, record, None)
    require_fit(draft)
    required = {n for e in draft.exhibits for m in e.measures for n in rows[m.series].pages}
    if not required <= set(record['pages']) <= source_pages(result).keys():
        raise ValueError('Incomplete or missing physical sources for review.')
    return draft, rows, record


def approved_record(result, checkpoint, review):
    draft, rows, record = restore(result, checkpoint)
    from adaptive_document_agent.models.decision import SemanticReview
    require_review(draft, review,pages=record['pages'])
    require_checks(record, review)
    from .decision_assurance import check_dated_copy
    check_dated_copy(draft,rows,record['numeric_bindings'])
    if 'audit' in record and not isinstance(review,SemanticReview):
        raise ValueError('Missing graded independent review.')
    if not record.get('focus', {}).get('relevant'):
        raise ValueError('Independent publication requires an evidence preflight.')
    return dict(record, review=review.model_dump(), fingerprint=fingerprint(
        result, draft, rows, record['pages'], review, record['continuation_offsets'],
        record['focus'], record['numeric_bindings'],record.get('qualitative_bindings'),record.get('review_scope')))


_preview = ContextVar('decision_preview', default=None)


def preview_active(record):
    token = _preview.get()
    return token is not None and token == digest(record)


@contextmanager
def diagnostic_preview(result, checkpoint):
    """Internal QA scope only. No review is created or persisted, even on failure."""
    _, _, record = restore(result, checkpoint)
    if result.decision_edition:
        raise ValueError('A preview cannot replace a published edition.')
    prior = result.decision_edition
    token = _preview.set(checkpoint['checksum'])
    try:
        result.decision_edition = record
        yield
    finally:
        result.decision_edition = prior
        _preview.reset(token)
