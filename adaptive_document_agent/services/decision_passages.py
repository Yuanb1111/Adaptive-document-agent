"""Page-bound literal paragraphs for qualitative claims. No text is executable."""
from hashlib import sha256
import re

from adaptive_document_agent.models.decision import QualitativeDisclosure
from .decision_references import points, TOKEN


def qualitative_targets(focus):
    return {i:t for i,t in enumerate(getattr(focus,'disclosures',()),1)
            if isinstance(t,QualitativeDisclosure)}


def _blocks(page):
    blocks = getattr(page,'text_blocks',None)
    if blocks:
        for index,block in enumerate(blocks):
            number = block.get('block_number',index)
            if type(number) is int and number>=0:
                yield 'b',number,block.get('text','')
    else:
        # Reuse literal paragraph boundaries for text-only ingestion.
        for index,raw in enumerate(re.split(r'\r?\n\s*\r?\n',page.text)):
            yield 't',index,raw


def passage_directory(result,focus):
    targets = qualitative_targets(focus)
    allowed = {n for t in targets.values() for n in t.source_pages}
    book = {}
    if not allowed:
        return book
    for page in result.document.pages:
        n = page.page_number
        if n not in allowed:
            continue
        text = ' '.join(page.text.split())
        for kind,index,raw in _blocks(page):
            quote = ' '.join(raw.split())
            if not quote or quote not in text or not re.search(r'[^\W\d_]',quote):
                continue
            key = f'p{n}{kind}{index}'
            if key in book:
                raise ValueError('Duplicate source block identifier.')
            book[key] = dict(page=n,block=index,kind=kind,quote=quote,
                             raw_sha256=sha256(raw.encode('utf-8')).hexdigest())
    if {p['page'] for p in book.values()}!=allowed:
        raise ValueError('Missing or unverifiable qualitative source paragraphs.')
    return book


def bind_passages(result,focus,draft,templates=None):
    """A page citation or a numeric match alone never proves a qualitative statement."""
    book = passage_directory(result,focus)
    targets = qualitative_targets(focus)
    bindings = {}
    for key,point in points(draft):
        seen = set()
        for link in point.passages:
            target = targets.get(link.disclosure)
            source = book.get(link.passage)
            if (not target or not source or source['page'] not in target.source_pages
                    or source['page'] not in point.context_pages):
                raise ValueError(f'Unknown, uncited or unrelated source paragraph at {key}.')
            if not re.search(r'[^\W\d_]',TOKEN.sub('',(templates or {}).get(key,point.text))):
                raise ValueError('A qualitative citation needs a visible statement.')
            pair = link.disclosure,link.passage
            if pair in seen:
                raise ValueError('Repeated paragraph in a decision point.')
            seen.add(pair)
            bindings.setdefault(key,[]).append(dict(disclosure=link.disclosure,passage=link.passage,**source))
    return bindings


def passage_notes(record,index):
    """Trace to the original physical page and exact block without copying PDF text into notes."""
    prefix = str(index)+'.'
    return [f"{key}  PDF {p['page']}  {p['passage']}  SHA256 {p['raw_sha256']}"
            for key,items in record.get('qualitative_bindings',{}).items() if key.startswith(prefix)
            for p in items]
