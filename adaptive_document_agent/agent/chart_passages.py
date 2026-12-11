"""Resolve chart source references to bounded, literal quotations from their original pages."""
import re
from adaptive_document_agent.models.executive_brief import BriefQuote
from .retained_literal_proof_references import literal_proof_catalog


MAX_EXHIBIT_PASSAGES = 8


def proof_aliases(passages):
    counts = {}
    aliases = {}
    for quote in passages.values():
        counts[quote.page] = counts.get(quote.page, 0) + 1
        aliases[f'p{quote.page}.{counts[quote.page]}'] = quote
    return aliases


class ExhibitPassages(dict):
    def __init__(self, source_pages):
        passages, rows = literal_proof_catalog(source_pages)
        super().__init__(proof_aliases(passages))
        self.pages = {p['page']: p['text'] for p in source_pages}
        self.spans = {key:(row['page'], row['start'], row['end'])
                      for key, row in zip(self, rows, strict=True)}

    def keys_within_quote(self, proof):
        """Recover passage IDs inside one unambiguous, previously published quotation."""
        page, literal = proof['page'], proof['text']
        original = self.pages.get(page, '')
        start = original.find(literal)
        if not literal or start < 0 or original.rfind(literal) != start:
            return []
        stop = start + len(literal)
        return [key for key, (number, first, last) in self.spans.items()
                if number == page and start <= first < last <= stop]

    def _locate(self, ref):
        if ref in self.spans:
            return self.spans[ref]
        # Some writers return a quotation instead of its key. Accept only a
        # unique continuous span of supplied text, retaining its physical
        # coordinates, punctuation, signs and case. Never expand it to the
        # surrounding passage or search outside the supplied evidence.
        words = ref.split()
        if 8 <= len(ref) <= 1800 and len(words) >= 2:
            pattern = re.compile(r'(?<!\S)' + r'\s+'.join(map(re.escape, words)) + r'(?!\S)')
            hits = ((page, start + match.start(), start + match.end())
                    for key, (page, start, _) in self.spans.items()
                    for match in pattern.finditer(self[key].text))
            span = next(hits, None)
            if span is not None and next(hits, None) is None:
                return span
        raise ValueError('Use only the exact supplied original passage IDs. Copy keys such as p12.3 '
                         'from original_passages, never its text or an invented ID.')

    def citations(self, references):
        spans = list(dict.fromkeys(self._locate(ref) for ref in dict.fromkeys(references)))
        if len(spans) > MAX_EXHIBIT_PASSAGES:
            packed = []
            for page, start, end in spans:
                if packed:
                    last_page, first, stop = packed[-1]
                    if (page == last_page and start >= stop and end - first <= 1800
                            and not self.pages[page][stop:start].strip()):
                        packed[-1] = page, first, end
                        continue
                packed.append((page, start, end))
            spans = packed
        if len(spans) > MAX_EXHIBIT_PASSAGES:
            raise ValueError('Use at most eight distinct original quotations for this exhibit. '
                             'Only adjacent fragments on the same page can share a quotation.')
        return [BriefQuote(page=p, text=self.pages[p][a:b]) for p, a, b in spans]
