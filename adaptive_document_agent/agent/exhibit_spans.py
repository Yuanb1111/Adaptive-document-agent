"""Physical continuity of explicitly cited excerpts, independent of packet chunking."""
from dataclasses import dataclass

from adaptive_document_agent.services.claim_facts import Reference


@dataclass(frozen=True)
class EvidenceSpan:
    source: Reference
    parts: tuple[tuple[str, Reference], ...]

    def contributing(self, excerpt, primary, *support):
        """Keep the excerpt's owner plus any cited antecedent or comparison window."""
        def overlaps(part, role):
            return part.page == role.page and part.start < role.end and role.start < part.end

        if not any(key == primary and overlaps(part, excerpt) for key, part in self.parts):
            raise ValueError("The designated passage does not contribute to this excerpt")
        return tuple(key for key, part in self.parts
                     if any(overlaps(part, role) for role in (excerpt, *support) if role))


def cited_span(owner, primary, pages):
    """Expose only the cited, uninterrupted run containing the primary reference."""
    refs = list(zip(owner.passage_ids, owner.evidence, strict=True))
    target = owner.evidence[owner.passage_ids.index(primary)]
    adjacent = sorted(((key, ref) for key, ref in refs if ref.page == target.page),
                      key=lambda item: item[1].start)
    originals = [p.text for p in pages if p.page_number == target.page]
    if not originals:
        # A retained quote on its own can never prove what occupied a gap.
        return EvidenceSpan(target, ((primary, target),))
    if len(originals) != 1:
        raise ValueError("Conflicting originals for a cited page")
    text, = originals
    group = []
    for key, ref in adjacent:
        if not (0 <= ref.start < ref.end <= len(text) and text[ref.start:ref.end] == ref.text):
            raise ValueError("Stale cited source fragment")
        if group:
            stop = group[-1][1].end
            if stop > ref.start:
                raise ValueError("Overlapping passage references")
            if text[stop:ref.start].strip():
                if any(k == primary for k, _ in group):
                    break
                group = []
        group.append((key, ref))
    first, last = group[0][1].start, group[-1][1].end
    return EvidenceSpan(Reference(target.page, first, last, text[first:last]), tuple(group))
