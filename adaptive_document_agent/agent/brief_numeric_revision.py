"""Check alternate decision wording against the finding's own selected original blocks."""
import json
import re

from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.models.executive_brief import BRIEF_LABEL_LIMIT, BriefQuote, ExecutiveBrief, ExecutiveBriefItem
from adaptive_document_agent.services.executive_brief import validate_executive_brief


def heading_lacks_year(proposal, blocks):
    """Avoid trying to fix a missing year in an immutable heading by rewriting only its body."""
    years = set(re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', proposal.heading))
    if not years or any(ref not in blocks for ref in proposal.source_block_ids):
        return False
    from adaptive_document_agent.services.quantity_notation import literal_quantity_numbers
    for ref in proposal.source_block_ids:
        years.difference_update(literal_quantity_numbers(blocks[ref]['text'], source=True))
    return bool(years)


def record_numeric_rejection(result, point, index, attempt, errors):
    result.validation_warnings.append(ValidationIssue(code='linked_brief_numeric_rejection', stage='report',
        severity='info', message=json.dumps(dict(point=index, attempt=attempt, proposed=point.model_dump(),
        errors=errors, semantic_approval=False), ensure_ascii=False)))


def choose_numeric_wording(proposal, blocks, result, excerpts=None):
    from .linked_decision_brief import ProposedPoint
    primary = ProposedPoint.model_validate(proposal.model_dump(exclude={'qualitative_alternative'}))
    refs = list(dict.fromkeys(primary.source_block_ids))
    if (not proposal.qualitative_alternative or len(primary.heading) > BRIEF_LABEL_LIMIT
            or any(k not in blocks for k in refs)):
        return primary
    evidence = [BriefQuote.model_validate(blocks[k]) for k in refs]
    for text in (primary.judgment, proposal.qualitative_alternative):
        if not 12 <= len(text.strip()) <= 475:
            continue
        item = ExecutiveBriefItem(label=primary.heading, text=text.strip(), evidence=evidence,
                                  comparison_table=primary.comparison_table, source_detail=primary.source_detail,
                                  analysis_slide_ids=list(dict.fromkeys(primary.exhibit_ids)))
        if not validate_executive_brief(ExecutiveBrief(items=[item]), result, excerpts=excerpts):
            return primary.model_copy(update={'judgment': text.strip()})
    # The ordinary validators must still report and block the rejected claim.
    return primary
