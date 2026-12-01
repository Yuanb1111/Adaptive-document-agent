"""Keep source-validated owner drafts across a sibling's failed copy merge."""


def restrict_revision(revision, owners):
    return revision.model_copy(update={
        'pages': {iid: page for iid, page in revision.pages.items() if iid in owners},
        'edits': {iid: edit for iid, edit in revision.edits.items() if iid in owners},
    })


def valid_siblings(revision, current, owners, *, validate, published, by_page, questions):
    from pydantic import ValidationError
    from .retained_page_revision import CopySpanError, merge_page_revisions, _unchanged_copy_errors
    from .retained_page_sources import RetainedPage
    from .published_description_edits import unresolved_published_comparisons

    saved = {}
    for iid in owners:
        owned = restrict_revision(revision, {iid})
        try:
            proposed = merge_page_revisions(owned, current, {iid}, published_descriptions=published)
        except (CopySpanError, ValidationError):
            continue
        page = proposed[iid]
        if page == RetainedPage.model_validate(current[iid]['page']) or validate(iid, page):
            continue
        if _unchanged_copy_errors(owned, current, proposed):
            continue
        if iid in published and iid in owned.edits and unresolved_published_comparisons(
                owned.edits[iid], page, by_page[iid], questions[iid]):
            continue
        saved[iid] = page
    return saved
