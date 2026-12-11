"""Lay out an already authored supplementary finding without changing its content."""
import re

from adaptive_document_agent.models.executive_brief import (
    BRIEF_EVIDENCE_LIMIT, BRIEF_LABEL_LIMIT, BriefQuote, ExecutiveBrief, ExecutiveBriefItem,
)
from adaptive_document_agent.services.executive_brief import validate_executive_brief


def split_reviewed_body(text: str, *, first_limit: int = 550) -> tuple[str, str] | None:
    """Use a complete sentence boundary, preserving every non-whitespace character."""
    if not first_limit < len(text) <= first_limit + 551:
        return None
    candidates = []
    for boundary in re.finditer(r'(?<=[.!?。！？])\s+|(?<=[。！？])(?=\S)', text):
        left, right = text[:boundary.start()].strip(), text[boundary.end():].strip()
        if re.search(r'\b(?:Mr|Mrs|Ms|Dr|Prof|No|Ltd|e\.g|i\.e)\.$', left, re.I):
            continue
        if 0 < len(left) <= first_limit and 0 < len(right) <= 550:
            candidates.append((left, right))
    return min(candidates, key=lambda pair: abs(len(pair[0]) - len(pair[1])), default=None)


def fit_section_paragraphs(sections, checks, passages, result, slots, audit):
    """Place adjacent authored paragraphs under their own section title, retaining both labels and citations."""
    excess = sum(len(row.conclusions) for row in sections.values()) - slots
    if excess <= 0:
        return True
    coverage = result.profile.source_coverage
    titles = {s.id: s.title.strip() for s in coverage.sections} if coverage else {}
    edits = []
    for sid, row in sections.items():
        title = titles.get(checks[sid].section_id, '')
        if row.disposition != 'include' or not 0 < len(title) <= BRIEF_LABEL_LIMIT:
            continue
        next_index = 0
        for i, (first, second) in enumerate(zip(row.conclusions, row.conclusions[1:])):
            if i < next_index or first.source_detail or second.source_detail:
                continue
            bodies = [item.label + ' — ' + item.text for item in (first, second)]
            refs = list(dict.fromkeys([*first.references, *second.references]))
            if (any(len(body) > 550 for body in bodies) or len(refs) > BRIEF_EVIDENCE_LIMIT
                    or any(k not in passages or passages[k]['page'] not in checks[sid].pages for k in refs)):
                continue
            # Combining the link destinations may not ground one paragraph's numbers in the other's sources.
            for item in (first, second):
                quotes = [BriefQuote(page=passages[k]['page'], text=passages[k]['text'].strip())
                          for k in dict.fromkeys(item.references)]
                bound = ExecutiveBriefItem(label=item.label, text=item.text, evidence=quotes)
                if validate_executive_brief(ExecutiveBrief(items=[bound]), result):
                    break
            else:
                paired = first.model_copy(update=dict(label=title, text=bodies[0], source_detail=bodies[1],
                                                     references=refs))
                edits.append((row, i, paired))
                next_index = i + 2
                if len(edits) == excess:
                    break
        if len(edits) == excess:
            break
    if len(edits) != excess:
        return False
    audit['paired_section_paragraphs'] = [
        dict(section=row.section_id, positions=[i, i + 1], references=paired.references) for row, i, paired in edits]
    for row, i, paired in reversed(edits):
        row.conclusions[i:i + 2] = [paired]
    return True
