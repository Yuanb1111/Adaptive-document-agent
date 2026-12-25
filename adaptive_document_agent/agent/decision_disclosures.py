"""Reopen a rejected checkpoint for a bounded, source-verified coverage revision."""
from collections import Counter

from pydantic import Field

from adaptive_document_agent.models.decision import (
    DecisionDraft, DecisionPage, DecisionPoint, DecisionTopic, Disclosure, Exhibit, ReaderCopy,
    SemanticReview, read_focus,
)
from adaptive_document_agent.services.decision_compiler import compile_record, restore, source_pages
from adaptive_document_agent.services.decision_evidence import digest, require_review, quoted_figures
from adaptive_document_agent.services.decision_references import expand, points, reference_book
from adaptive_document_agent.services.decision_scope import section_number
from .decision_findings import FindingEvidence, extend_agenda, repair_sources


class PointChange(ReaderCopy):
    page: int = Field(ge=1)
    point: int = Field(ge=1, le=4)
    replacement: DecisionPoint


class ExhibitChange(ReaderCopy):
    page: int = Field(ge=1)
    replacement: Exhibit


class CoveragePatch(ReaderCopy):
    parent: str
    verdict: str
    disclosures: list[Disclosure] = Field(min_length=1, max_length=32)
    points: list[PointChange]
    exhibits: list[ExhibitChange]


class EvidenceRepair(CoveragePatch):
    """Explicit migration for a historical rejection with disputed point links."""
    topics: list[DecisionTopic] = Field(min_length=1,max_length=32)


class ScopedRepair(ReaderCopy):
    """A proposal limited to the affected pages, without any approval field."""
    points: list[PointChange]
    exhibits: list[ExhibitChange]
    additions: list[FindingEvidence] = Field(default_factory=list,max_length=32)


class ScopedPatch(CoveragePatch):
    disclosures: list[Disclosure] = Field(default_factory=list,max_length=32)
    additions: list[FindingEvidence] = Field(default_factory=list,max_length=32)


def _repair_pages(draft, review):
    if review.accepted or any(f.severity=='critical' for f in review.findings):
        raise ValueError('Only a rejected noncritical edition can receive a scoped repair.')
    affected = set()
    for finding in review.findings:
        if finding.severity not in ('major', 'minor'):
            continue
        if not finding.authored_pages or not finding.physical_sources:
            raise ValueError('A scoped repair requires specific locations and physical sources.')
        affected.update(finding.authored_pages)
    if not affected or not affected <= set(range(1, len(draft.pages)+1)):
        raise ValueError('Missing or invalid repair locations.')
    return affected


def _require_rejected(draft, review, patch):
    if isinstance(review,SemanticReview):
        allowed = _repair_pages(draft, review)
        if not {e.page for e in [*patch.points,*patch.exhibits]} <= allowed:
            raise ValueError('Repairs must stay within the identified major and minor findings.')
        return
    try:
        require_review(draft,review)
    except ValueError:
        if (isinstance(patch,EvidenceRepair) and not review.accepted and review.language_correct
                and not review.evidence_supported and not review.coverage_complete
                and sorted(review.supported_exhibits)==list(range(1,len(draft.exhibits)+1))):
            linked = {(n,j) for n,page in enumerate(draft.pages,1)
                      for j,p in enumerate(getattr(page,'points',()),1) if p.exhibit}
            if not linked or not linked<={(p.page,p.point) for p in patch.points}:
                raise ValueError('Reconcile each disputed historical link explicitly.')
            return
        if (not review.accepted and not review.coverage_complete and review.evidence_supported
                and review.language_correct and sorted(review.supported_exhibits)==list(range(1,len(draft.exhibits)+1))):
            return
        raise ValueError('Coverage repair cannot resolve a different kind of rejection.') from None
    raise ValueError('The proposal was not rejected for incomplete coverage.')


def _series(draft):
    return {m.series for e in draft.exhibits for m in e.measures}


def _restore_templates(draft, record):
    for key,point in points(draft):
        if key in record['templates']:
            point.text = record['templates'][key]
    # Undo only the compiler's own continuation splits before repaginating.
    for number in sorted(map(int,record['continuation_offsets']),reverse=True):
        i = number-1
        page = draft.pages.pop(i)
        previous = draft.pages[i-1]
        if (not isinstance(page,DecisionPage) or not isinstance(previous,DecisionPage)
                or (page.title,page.takeaway)!=(previous.title,previous.takeaway)):
            raise ValueError('Invalid continuation in parent checkpoint.')
        previous.points.extend(page.points)
        if i<draft.introduction_after:
            draft.introduction_after -= 1


def revise_disclosures(result, parent, review, patch, *, fit=None):
    original,rows,record = restore(result,parent)
    if patch.parent!=parent['checksum'] or patch.verdict!=digest(review.model_dump()):
        raise ValueError('Coverage revision is not bound to this draft and verdict.')
    _require_rejected(original,review,patch)
    draft = original.model_copy(deep=True)
    _restore_templates(draft,record)
    pages = source_pages(result)
    cited = {n for edit in patch.points for n in edit.replacement.context_pages}
    if not cited<=pages.keys():
        raise ValueError('Missing revision page.')
    from adaptive_document_agent.services.decision_literals import bind_literals
    book = reference_book(quoted_figures(result,cited),{n:pages[n] for n in cited},calendar_refs=True)
    patch = patch.model_copy(deep=True)
    for edit in patch.points:
        p = edit.replacement
        p.text = bind_literals(p.text,p.context_pages,book,pages)
        expand(p.text,p.context_pages,book,strict=True)
    scope = dict(record['focus'])
    if isinstance(review,SemanticReview):
        # A graded reviewer sees expanded positions. Project edits back onto the
        # intact section before reflow, without moving any neighboring point.
        if not isinstance(patch,ScopedPatch) or patch.disclosures:
            raise ValueError('Use scoped findings for a graded decision.')
        scope = extend_agenda(record,review,patch,rows,book,pages)
        offsets = {int(n):count for n,count in record['continuation_offsets'].items()}
        for edit in [*patch.points,*patch.exhibits]:
            if isinstance(edit,PointChange):
                page = original.pages[edit.page-1]
                if not isinstance(page,DecisionPage) or (edit.page+1 in offsets and edit.point>len(page.points)):
                    raise ValueError('Cannot displace a later continuation.')
                edit.point += offsets.get(edit.page,0)
            edit.page = section_number(edit.page, offsets)
    used = set(record['pages'])
    targets = [(x.page,x.point) for x in patch.points]+[(x.page,0) for x in patch.exhibits]
    if not targets or any(n>len(draft.pages) or count!=1 for (n,_),count in Counter(targets).items()):
        raise ValueError('Invalid or duplicate revision location.')
    for change in patch.exhibits:
        if not isinstance(draft.pages[change.page-1],Exhibit):
            raise ValueError('Do not move the existing narrative and exhibit links.')
        draft.pages[change.page-1] = change.replacement.model_copy(deep=True)
        used.update(change.replacement.context_pages)
    if not _series(original)<=_series(draft):
        raise ValueError('Coverage repair dropped a reviewed financial series.')
    for edit in patch.points:
        page = draft.pages[edit.page-1]
        if not isinstance(page,DecisionPage) or edit.point>len(page.points)+1:
            raise ValueError('Invalid narrative revision location.')
        page.points[edit.point-1:edit.point] = [edit.replacement]
    used.update(cited)
    if isinstance(patch,EvidenceRepair):
        if 'topics' in scope:
            raise ValueError('Cannot overwrite a previous materiality agenda.')
        scope['topics']=[t.model_dump() for t in patch.topics]
    focus = read_focus(dict(scope,disclosures=[
        *scope.get('disclosures',[]),*(item.model_dump() for item in patch.disclosures)]))
    draft = DecisionDraft.model_validate(draft.model_dump())
    revision = (record, review, patch) if isinstance(review, SemanticReview) else None
    revised = compile_record(result,draft,rows,used,focus=focus,legacy=not record['strict_ids'],
                             reused=True,revision=revision,fit=fit)
    new = revised['record']
    if revision is not None:
        authorized = set(record['pages']) | repair_sources(record, review, pages)
        if not set(new['pages']) <= authorized:
            raise ValueError('A correction introduced sources outside the reviewed scope.')
    def bound(record):
        return {c.get('observation') or c.get('reference') for b in record['numeric_bindings'].values()
                for c in b['cells']} - {None}
    if not bound(record)<=bound(new):
        raise ValueError('Coverage repair removed an existing evidence binding.')
    if not isinstance(review,SemanticReview) and not (_series(draft)-_series(original) or bound(new)-bound(record)):
        raise ValueError('A revision must add visible evidence.')
    if new['draft']==record['draft']:
        raise ValueError('No change to the rejected proposal.')
    return revised


def repair_major_findings(gateway, result, parent, archived):
    """One explicit repair step for an already rejected run, never an implicit retry."""
    from .decision_edition import _ask, _inventory
    from adaptive_document_agent.services.decision_reconciliation import sparse_options
    from adaptive_document_agent.services.decision_passages import passage_directory
    from adaptive_document_agent.services.decision_references import date_references, writer_references
    from adaptive_document_agent.models.decision import FittedCopy
    draft,rows,record = restore(result,parent)
    if (archived.get('operation')!='SemanticReview' or archived.get('parent')!=parent['checksum']
            or archived.get('source_sha256')!=result.document.sha256 or 'audit' not in record):
        raise ValueError('A scoped repair needs the paired original graded decision.')
    review = SemanticReview.model_validate(archived['proposal'])
    affected = _repair_pages(draft, review)
    pages = source_pages(result)
    requested = repair_sources(record,review,pages)
    context = {n:pages[n] for n in sorted(set(record['pages'])|requested)}
    correction = _ask(gateway,ScopedRepair,
        'Edit only affected authored pages, using their one-based page and point numbers. Resolve the '
        'specific major and minor findings together. Ignore suggestions for edit scope. Preserve all '
        'evidence and unchanged content. Start each edit from its original template. Keep all tokens. '
        'Use one or two short, complete sentences per point. Stay within the original space. '
        'Use [[ID]] from references or dates_by_page for every quantity and date including years. '
        'No typed digits, spelled out dates, added signs or parentheses. Use the exact date ID from '
        'the paragraph supporting the claim. Use context_pages for direct sources and supporting_series with exhibit null '
        'for exact exhibit links. Preserve or correct qualitative passages using the original paragraph IDs. '
        'For each major material_omission provide additions identifying the finding and original topic by '
        'one-based position and the new series, references or passages used on its affected pages. '
        'Index findings across all severities. Other categories need no additions. For a qualitative '
        'addition use the next disclosure index after all original disclosures. Return only changed '
        'points and exhibits. Keep every financial series. Preserve restored_labels exactly. For disputes '
        'over metric names, keep the full original row label when languages match and explain its role '
        'separately. Verify the original text of each newly retrieved '
        'page and bind new visible evidence from each one to the relevant finding.',
        dict(affected=sorted(affected),newly_retrieved=sorted(requested),findings=[f.model_dump() for f in review.findings],
             proposal=draft.model_dump(),templates=record['templates'],physical_pages=context,
             dates_by_page=date_references(context),
             restored_labels=record.get('review_scope',{}).get('restored_labels',{}),
             sparse_adjustments=sparse_options(rows,context),
             catalogue=_inventory(rows),references=writer_references(result,context),preflight=record['focus'],
             source_paragraphs=passage_directory(result,read_focus(record['focus']))))
    patch = ScopedPatch(parent=parent['checksum'],verdict=digest(review.model_dump()),**correction.model_dump())
    def fit(fields):
        # A scoped edit may increase the occupied lines. Only refit copy on
        # the affected, unchanged physical page map. Verify all bindings again.
        if record['continuation_offsets'] or any(int(k.split('.')[1])+1 not in affected for k in fields):
            raise ValueError('Cannot fit outside the cited repair scope.')
        return _ask(gateway, FittedCopy,
            'Shorten only the listed fields. Preserve each qualification and complete the sentence. '
            'Use template when present. Retain every [[ID]] in order. No new numbers or signs. '
            'Allow room for the expanded text. Return each field exactly once.', fields)
    return revise_disclosures(result,parent,review,patch,fit=fit)
