"""Resolve a requested list against complete, contiguous physical source paragraphs."""
import re

from adaptive_document_agent.models.executive_brief import BriefQuote

_MARK = r'[•●▪]'
_BULLET = re.compile(rf'^{_MARK}\s+\S')
_CONTINUE = re.compile(r'[;；](?:\s+(?:and|or))?$', re.I)
_FOLIO = re.compile(r'[-–—]?\s*\d{1,5}\s*[-–—]?')
_LEAD = re.compile(rf'^(.*?[:：]) (?={_MARK} )')


def _blocks(page):
    return [' '.join(s.split()) for s in re.split(r'\n\s*\n', page.text) if s.strip()]


def list_source(result, page, intro):
    """A continuation must begin with another bullet after a matching running header."""
    from .review_source_notes import original_sentence
    pages = {p.page_number:p for p in result.document.pages}
    if page not in pages or not intro.endswith((':', '：')):
        return None
    source = _blocks(pages[page])
    anchors = [i for i, text in enumerate(source) if text.endswith(intro)]
    if len(anchors) != 1:
        return None
    original_sentence(pages[page].text, intro, list_intro=True)
    pending = source[anchors[0]+1:]
    current = page
    items = []
    while pending:
        item = pending.pop(0)
        if not _BULLET.match(item) or re.search(rf'\s{_MARK} ', item):
            return None
        items.append((current, item))
        if pending and _BULLET.match(pending[0]):
            if not (_CONTINUE.search(item) or item.endswith(('.', '!', '?', '。'))):
                return None
            continue
        if _CONTINUE.search(item):
            if (current != page or current+1 not in pages
                    or (pending and (len(pending) != 1 or not _FOLIO.fullmatch(pending[0])))):
                return None
            current += 1
            pending = _blocks(pages[current])
            if len(pending) < 2 or pending.pop(0) != source[0] or not _BULLET.match(pending[0]):
                return None
            continue
        if not item.endswith(('.', '!', '?', '。')) or len(items) < 2:
            return None
        full = ' '.join([intro, *(s for _, s in items)])
        if (len(full) > 1800 or any(n != page and len(s) < 8 for n,s in items)):
            return None
        return full, [BriefQuote(page=n, text=s) for n,s in items if n != page]
    return None


def list_quote(note, result, allowed_pages):
    """A stored list must exactly match all original items, including the last one."""
    text = ' '.join(note.sentence.split())
    lead = _LEAD.match(text)
    if note.cells or not lead:
        return None
    span = list_source(result, note.page, lead[1])
    if not span or span[0] != text or any(q.page not in allowed_pages for q in span[1]):
        raise ValueError('A list quotation requires every item and each original continuation page.')
    return text


def contains_request(sentence, requested):
    """Require a whole cited lead or a complete requested statement inside an expanded list."""
    lead = _LEAD.match(sentence)
    text = ' '.join(requested.split())
    return bool(lead and (lead[1] == text or (
        text.endswith(('.', '!', '?', ';', '；', '。')) and sentence.count(text) == 1
        and re.search(rf'(?<=[.!?。•●▪]) {re.escape(text)}(?= |$)', sentence))))


def expand_request(result, note, existing, authored):
    """Resolve a new lead or a follow-up on a previously published list lead."""
    if note.cells or note.replaces:
        return None
    targets = [(i, ' '.join(n['sentence'].split())) for i,n in enumerate(existing)
               if i >= authored and n['page'] == note.page and not n.get('cells')
               and not n.get('replaces') and n['sentence'].rstrip().endswith((':', '：'))]
    if note.sentence.rstrip().endswith((':', '：')):
        lead = ' '.join(note.sentence.split())
        targets = [(next((i for i,s in targets if s == lead), None), lead)]
    matches = []
    for index, intro in targets:
        span = list_source(result, note.page, intro)
        if span and contains_request(span[0], note.sentence):
            data = note.model_dump(exclude_none=True)
            data['sentence'] = span[0]
            matches.append((index, data, span[1]))
    return matches[0] if len(matches) == 1 else None
