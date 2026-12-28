"""Literal evidence ranges. Only layout whitespace may differ from the PDF."""
from dataclasses import dataclass
from itertools import groupby
import re

from adaptive_document_agent.models.summary import SummaryRange


def span(source, start, end):
    if not 0 <= start < end <= len(source):
        raise ValueError('Summary citation is outside its owned source')
    return SummaryRange(start=start, end=end, text=source[start:end])


@dataclass(frozen=True)
class LiteralIndex:
    text: str
    offsets: tuple[int, ...]

    @classmethod
    def build(cls, source):
        characters, positions = [], []
        for space, group in groupby(enumerate(source), key=lambda pair: pair[1].isspace()):
            if space:
                positions.append(next(group)[0])
                characters.append(' ')
            else:
                for index, char in group:
                    characters.append(char)
                    positions.append(index)
        return cls(''.join(characters), tuple(positions) + (len(source),))

    def _views(self, source, needle):
        yield self.text, self.offsets
        # A compound word may wrap just after its printed hyphen. Keep the
        # hyphen itself, every digit, inline spaces and paragraph boundaries.
        # Only this lookup view changes. Offsets still point into the raw page.
        if not re.search(r'[^\W\d_][-‐][^\W\d_]', needle):
            return
        gaps = {m.start() for m in re.finditer(
            r'(?<=[^\W\d_][-‐])[ \t]*\r?\n[ \t]*(?=[^\W\d_])', source)}
        if gaps:
            keep = [i for i in range(len(self.text)) if self.offsets[i] not in gaps]
            yield ''.join(self.text[i] for i in keep), tuple(self.offsets[i] for i in keep)

    def locate(self, source, citation):
        needle = ' '.join(citation.split())
        locations = set()
        if needle:
            for text, offsets in self._views(source, needle):
                first = text.find(needle)
                if first < 0:
                    continue
                if text.find(needle, first+1) != -1:
                    raise ValueError('A complete summary passage must have one literal location in its part')
                locations.add((offsets[first], offsets[first+len(needle)-1] + 1))
        if len(locations) != 1:
            raise ValueError('A complete summary passage must have one literal location in its part')
        (start, end), = locations
        if ((start and source[start-1].isalnum() and source[start].isalnum())
                or (end < len(source) and source[end-1].isalnum() and source[end].isalnum())):
            raise ValueError('A summary citation cannot cut through a word or number')
        return span(source, start, end)


def locate_range(source, citation):
    return LiteralIndex.build(source).locate(source, citation)


def line_bounds(source, first, scope):
    return (first + source.count('\n', 0, scope.start),
            first + source.count('\n', 0, scope.end - 1))
