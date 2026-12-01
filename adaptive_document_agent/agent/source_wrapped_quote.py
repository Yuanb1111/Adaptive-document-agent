"""Recover an omitted opening line of an already cited, wrapped source sentence."""
import re


def complete_opening_line(quote, page):
    if page.count(quote.text) != 1 or not quote.text[0].islower():
        return None
    offset = page.index(quote.text)
    before = page[:offset]
    line_start = before.rfind('\n') + 1
    if before[line_start:].strip() or not line_start:
        return None
    preceding = before[:line_start].rstrip('\r\n')
    # A blank line marks a different paragraph.
    if page[len(preceding):line_start].count('\n') != 1:
        return None
    start = preceding.rfind('\n') + 1
    opening = preceding[start:].strip()
    if not opening or opening.endswith(('.', '!', '?', ':', ';')):
        return None
    earlier = preceding[:start].splitlines()
    if earlier and earlier[-1].strip() and not earlier[-1].rstrip().endswith(('.', '!', '?')):
        return None
    end = re.search(r'[.!?](?=\s|$)', quote.text)
    if not end:
        return None
    literal = page[start:offset + end.end()].strip()
    if not 8 <= len(literal) <= 1800:
        return None
    return type(quote)(page=quote.page, text=literal)


def repair_wrapped_reference(draft, result, brief, checks, error, frozen, validate):
    """Return only a unique repair that passes every original deterministic check."""
    from .source_integration_review import SourceIntegrationDraft
    pages = {p.page_number: p.text for p in result.document.pages}
    candidates = []
    for i, item in enumerate(draft.additions):
        if i + len(brief.items) in frozen or not str(error).startswith(item.label + ': unsupported numeric claims '):
            continue
        for quote in item.evidence:
            complete = complete_opening_line(quote, pages.get(quote.page, ''))
            if complete is None or complete in item.evidence:
                continue
            candidate = draft.model_copy(deep=True)
            candidate.additions[i].evidence.append(complete)
            try:
                candidate = SourceIntegrationDraft.model_validate(candidate.model_dump())
                merged = validate(candidate, result, brief, checks)
            except ValueError:
                continue
            candidates.append((candidate, merged, complete))
    if len(candidates) != 1:
        raise error
    return candidates[0]
