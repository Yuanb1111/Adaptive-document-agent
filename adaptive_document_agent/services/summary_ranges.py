"""Literal evidence ranges. Only layout whitespace may differ from the PDF."""
from dataclasses import dataclass
from itertools import groupby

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

    def locate(self, source, citation):
        needle = ' '.join(citation.split())
        first = self.text.find(needle)
        if not needle or first < 0 or self.text.find(needle, first+1) != -1:
            raise ValueError('A complete summary passage must have one literal location in its part')
        start, end = self.offsets[first], self.offsets[first+len(needle)]
        if ((start and source[start-1].isalnum() and source[start].isalnum())
                or (end < len(source) and source[end-1].isalnum() and source[end].isalnum())):
            raise ValueError('A summary citation cannot cut through a word or number')
        return span(source, start, end)


def locate_range(source, citation):
    return LiteralIndex.build(source).locate(source, citation)


def line_bounds(source, first, scope):
    return (first + source.count('\n', 0, scope.start),
            first + source.count('\n', 0, scope.end - 1))
