"""Order review disclosures by original position. Never infer which facts to keep."""
from itertools import groupby


def source_order(notes, authored, pages):
    """Sort only contiguous, same-page review additions. Never cross an explicit edit."""
    result = list(notes[:authored])

    def segment(note):
        return None if note.get('replaces') else note['page']

    for page, items in groupby(notes[authored:], segment):
        group = list(items)
        if page is not None and len(group) > 1:
            text = ' '.join(pages[page].split())
            sentences = [' '.join(item['sentence'].split()) for item in group]
            if all(s and text.count(s) == 1 for s in sentences):
                group = [item for _, item in sorted(
                    zip((text.index(s) for s in sentences), group, strict=True),
                    key=lambda pair: pair[0])]
        result.extend(group)
    return result


def covered_replacement(note, existing, authored):
    """A precise reviewer edit can point to an already visible, cell-bound table note.

    Never remove a writer quotation on the strength of a substring, commentary
    or a matching amount. Both the original and the replacement must have been
    displayed, and the caller must validate the surviving note with all cells.
    """
    if not note.replaces or not authored:
        return None
    matches = [i for i, item in enumerate(existing[:authored])
               if not item.get('cells') and not item.get('replaces')
               and 'The source states, “' + ' '.join(item['sentence'].split()) + '”' == note.replaces]
    if len(matches) != 1:
        return None
    target = existing[matches[0]]
    supplied = [c.model_dump() for c in note.cells]
    replacements = [item for item in existing[authored:]
                    if item['page'] == note.page and not item.get('replaces') and item.get('cells')
                    and (not supplied or item['cells'] == supplied)
                    and ' '.join(item['sentence'].split()) == ' '.join(note.sentence.split())]
    if len(replacements) != 1 or ' '.join(target['sentence'].split()) == ' '.join(note.sentence.split()):
        return None
    return matches[0]


def reviewed_replacement(note, existing, authored, paragraphs):
    """Only a new, exact reviewer instruction may supersede a previous literal.

    Never remove cells, an authored quotation, an earlier correction or part
    of a sentence. The caller must still revalidate the proposed replacement.
    """
    if not note.replaces or note.cells or sum(p.count(note.replaces) for p in paragraphs) != 1:
        return None
    targets = [i for i, raw in enumerate(existing)
               if i >= authored and not raw.get('cells') and not raw.get('replaces')
               and 'The source states, “' + ' '.join(raw['sentence'].split()) + '”' == note.replaces]
    if len(targets) != 1:
        return None
    target, = targets
    if ' '.join(existing[target]['sentence'].split()) == ' '.join(note.sentence.split()):
        return None
    revised = existing.copy()
    revised.pop(target)
    replacement = note.model_dump(exclude_none=True, exclude={'replaces'})
    if replacement not in revised:
        revised.insert(target, replacement)
    return revised


def requested_note_visible(note, notes, paragraphs):
    """Match only the requested full note or its fully expanded list."""
    from .review_list_evidence import contains_request
    requested = note.model_dump(exclude_none=True)
    if requested in notes:
        return True
    if note.replaces:
        return (not any(note.replaces in p for p in paragraphs)
                and note.model_dump(exclude_none=True, exclude={'replaces'}) in notes)
    return not note.cells and any(n['page'] == note.page and not n.get('cells')
        and not n.get('replaces') and contains_request(n['sentence'], note.sentence) for n in notes)
