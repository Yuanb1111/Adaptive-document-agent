"""Verify complete source assignment and exact model decisions, never importance."""
from typing import ClassVar

from adaptive_document_agent.models import PipelineResult
from adaptive_document_agent.models.executive_brief import ExecutiveBrief, ExecutiveBriefItem, BriefQuote
from adaptive_document_agent.models.summary import SummaryReview
from adaptive_document_agent.services.executive_brief import validate_executive_brief
from adaptive_document_agent.services.source_quotes import normalize_quote
from adaptive_document_agent.services.summary_reference import standalone_reference
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
from pydantic import Field
from adaptive_document_agent.utils.validation_memo import ValidationMemo


_reading_memo = ValidationMemo()


class SummaryEvidenceItem(ExecutiveBriefItem):
    """Reading facts keep their own limit; brief display limits do not apply."""
    unlinked_evidence_limit: ClassVar[int] = 512
    label: str = Field(min_length=1, max_length=6000)
    text: str = Field(min_length=1, max_length=6000)
    evidence: list[BriefQuote] = Field(min_length=1, max_length=unlinked_evidence_limit)


def annotation_numbers(part, block):
    """Unsupported internal annotation tokens, separate from factual claims."""
    import re
    annotation = part.title + ' ' + part.reading_note
    annotation = re.sub(r'(?i)\bpage\s+' + str(block.page) + r'\b', 'page', annotation)
    annotation = re.sub(r'(?i)\blines?\s+(\d+)(?:\s*[-–]\s*(\d+))?',
        lambda m: 'source lines' if part.start_line <= int(m[1]) <= int(m[2] or m[1]) <= part.end_line
        else m[0], annotation)
    return PresentationPlanValidator._numbers(annotation) - PresentationPlanValidator._numbers(block.text)


def fact_errors(fact, result: PipelineResult, source_text: str, page: int, *, literal_reading=False,
                part=None) -> list[str]:
    from .summary_value_binding import evidence_quotes, value_errors
    errors = value_errors(fact, result, source_text, page, part)
    if fact.source_pages != [page]:
        errors.append('Each reading fact needs its exact source page')
    if normalize_quote(fact.source_quote) not in normalize_quote(source_text):
        errors.append('Quote is absent from the assigned source part')
    if len(fact.source_quote.strip()) < 8 and not (
            literal_reading and fact.evidence_only and fact.text == fact.source_quote == source_text.strip()):
        errors.append('Short evidence must be the complete literal reading part and cannot support slide copy')
    # A literal internal reading extract makes no new numerical assertion.
    # The editorial stage still validates its independently authored slide copy.
    if literal_reading and fact.text == fact.source_quote:
        from .quantity_notation import literal_quantity_numbers
        if literal_quantity_numbers(fact.label) - literal_quantity_numbers(source_text, source=True):
            errors.append('Extract label contains unsupported numbers')
        return errors
    from .source_quotes import split_literal_quote
    try:
        chunks = [chunk for quote in evidence_quotes(fact) for chunk in split_literal_quote(quote)]
    except ValueError as exc:
        return errors + [str(exc)]
    brief = ExecutiveBrief(title='Summary', items=[SummaryEvidenceItem(label=fact.label, text=fact.text,
        evidence=[BriefQuote(page=page, text=chunk) for chunk in chunks])])
    errors.extend(validate_executive_brief(brief, result, excerpts={page: source_text}))
    return errors


def reading_errors(review: SummaryReview, result: PipelineResult, *, complete_scope=True) -> list[str]:
    """Reuse exact reading checks while validating every changed source input.

    Reading depends on the complete document (including geometry/outline),
    retained observations, and reading assignment. Audience selection, layout
    and independent semantic approval are checked separately on every call.
    """
    fields = {'document_id', 'document_sha256', 'source_pages', 'source_blocks',
              'parts', 'scope_ranges'}
    inputs = [str(complete_scope), review.model_dump_json(include=fields),
              result.document.model_dump_json()]
    inputs.extend(item.model_dump_json() for item in result.observations)
    return _reading_memo.check(inputs, lambda: _reading_errors(review, result, complete_scope=complete_scope))


def _reading_errors(review: SummaryReview, result: PipelineResult, *, complete_scope=True) -> list[str]:
    errors = []
    geometry_cache = {}
    if not review.source_pages or not review.source_blocks or not review.parts:
        errors.append('Complete Summary reading requires supplied source pages, blocks and parts')
    if (review.document_id, review.document_sha256) != (result.document.document_id, result.document.sha256):
        errors.append('Summary reading belongs to a different document')
    pages = {p.page_number: p.text for p in result.document.pages}
    if len(set(review.source_pages)) != len(review.source_pages) or not set(review.source_pages) <= pages.keys():
        errors.append('Summary reading has invalid source pages')
    if complete_scope:
        from .summary_source import summary_scope
        try:
            if review.source_pages != summary_scope(result, review.scope_ranges):
                errors.append('Summary reading omits or changes its complete source scope')
        except ValueError as exc:
            errors.append(str(exc))
    blocks = {b.id: b for b in review.source_blocks}
    if len(blocks) != len(review.source_blocks):
        errors.append('Summary source block IDs repeat')
    for page in review.source_pages:
        spans = sorted((b for b in review.source_blocks if b.page == page), key=lambda b: b.char_start)
        end = 0
        for block in spans:
            if ((complete_scope and block.char_start != end) or block.char_start < 0
                    or block.char_end <= block.char_start
                    or block.text != pages.get(page, '')[block.char_start:block.char_end]):
                errors.append('Summary source blocks skip, overlap or alter source text')
            end = block.char_end
        if complete_scope and end != len(pages.get(page, '')):
            errors.append('Summary page was not completely supplied')
    if any(b.page not in review.source_pages for b in review.source_blocks):
        errors.append('Summary source block is outside the selected scope')
    ids = set()
    for part in review.parts:
        if part.id in ids:
            errors.append('Summary part IDs repeat')
        ids.add(part.id)
        block = blocks.get(part.block_id)
        if block is None:
            errors.append('Summary part cites an unknown source block')
            continue
        lines = block.text.splitlines(keepends=True)
        if not 1 <= part.start_line <= part.end_line <= len(lines):
            errors.append('Summary part has an invalid source line range')
            continue
        source = ''.join(lines[part.start_line-1:part.end_line])
        if part.source_page != block.page or part.source_text != source:
            errors.append('Summary part changed source text or page')
        if not part.title.strip() or not part.reading_note.strip():
            errors.append('Every Summary part needs a title and reading explanation')
        # Internal reading annotations describe partitions of the supplied
        # block, including nearby headings and explicit page/line metadata.
        # They are never eligible slide facts. Facts below remain bound to
        # their own literal passage; context cannot lend them values or units.
        if annotation_numbers(part, block):
            errors.append('Summary part title/reading note contains unsupported numbers')
        location = f'Page {block.page}, lines {part.start_line}-{part.end_line}'
        if part.role == 'reference':
            if part.facts or not standalone_reference(source):
                errors.append(f'{location}: a standalone reference requires a literal pointer with no facts')
        if part.role in {'layout', 'heading'} and part.facts:
            errors.append('Layout-only material cannot supply factual slide copy')
        if part.role == 'content' and not part.facts:
            errors.append(f'{location}: Every substantive Summary part needs a supported fact for complete coverage')
        visible_length = len(' '.join(source.split()))
        if part.role == 'heading' and (visible_length > 180 or len([line for line in source.splitlines() if line.strip()]) > 2):
            errors.append('Heading-only classification cannot hide a substantive source passage')
        if part.role == 'layout':
            from .summary_layout_evidence import mechanical_layout
            if not mechanical_layout(source, block.page, result, geometry_cache=geometry_cache):
                # Length can expose hidden prose, but must not veto a group
                # whose individual source header/footer lines are all proved.
                if visible_length > 180:
                    errors.append('Layout-only classification cannot hide a substantive source passage')
                errors.append('Nonblank layout needs source header/footer evidence; re-read this range for substantive content')
        if part.bound_fact_indices != tuple(i for i, f in enumerate(part.facts) if f.value_evidence):
            errors.append('Summary part lost or changed its measured facts')
        for fact in part.facts:
            errors.extend(fact_errors(fact, result, source, block.page, literal_reading=True, part=part))
    for block in review.source_blocks:
        spans = sorted((p for p in review.parts if p.block_id == block.id), key=lambda p: p.start_line)
        end = 0
        for part in spans:
            if part.start_line != end + 1:
                errors.append('Summary parts skip or overlap supplied source lines')
            end = part.end_line
        if end != len(block.text.splitlines(keepends=True)):
            errors.append('Summary block was not completely read and assigned')
    return list(dict.fromkeys(errors))


def presentation_errors(review: SummaryReview, slide_pages, result: PipelineResult, *, validate_reading=True,
                        verify_compact_review=True) -> list[str]:
    errors = reading_errors(review, result) if validate_reading else []
    parts = {p.id: p for p in review.parts}
    used, copy_seen, page_ids = set(), set(), set()
    continuations, compact_continuations = {}, {}
    body_pages = [page for page in slide_pages if page.placement == 'body']
    if review.max_intro_slides is not None and len(body_pages)>review.max_intro_slides:
        errors.append(f'Complete introduction exceeds its {review.max_intro_slides}-page limit: '
                      f'pagination produced {len(body_pages)} physical body slides from '
                      f'{sum(len(p.items) for p in body_pages)} paragraphs. Logical groups are not physical slides; '
                      'synthesize shorter body copy and combine related claims without losing their evidence.')
    if slide_pages and not body_pages:
        errors.append('The introduction needs a verified opening in the presentation body')
    requirements = result.profile.report_requirements
    from .slide_budgets import resolved_limits
    limits = resolved_limits(requirements, section='introduction', scope='all')
    if limits and len(slide_pages) > min(limits):
        errors.append(f'Complete introduction including its appendix exceeds the {min(limits)}-page limit')
    if len(body_pages) != len(slide_pages) and not (requirements and any(
            r.kind == 'slide_limit' and r.resolution == 'resolved' and r.slide_scope == 'body'
            for r in requirements.items)):
        errors.append('Supporting introduction appendices require an explicit body-only slide budget')
    for page in slide_pages:
        if page.id in page_ids:
            errors.append('Summary slide IDs repeat')
        page_ids.add(page.id)
        if not page.title.strip() or not page.source_section.strip():
            errors.append('Summary slide needs a title and source section')
        # Two tiny sentences must not become a separate, nearly empty slide.
        import unicodedata
        display_length = sum(2 if unicodedata.east_asian_width(c) in {'W', 'F'} else 1
                             for item in page.items for c in item.text.strip())
        if len(page.items) > 1 and display_length < 180:
            errors.append('Sparse Summary slide: merge its supported facts or omit it; never pad copy')
        for item in page.items:
            from .presentation_brief import is_technical_copy
            if is_technical_copy(item.text):
                errors.append('Summary slide copy would be withheld by audience layout checks')
            known = [parts[pid] for pid in item.part_ids if pid in parts]
            if item.evidence_only or (item.reading_fact_copy and any(f.evidence_only for p in known for f in p.facts)):
                errors.append('Literal reading passages require model-authored editorial copy before presentation')
            if len(known) != len(item.part_ids) or len(set(item.part_ids)) != len(item.part_ids):
                errors.append('Summary slide item cites unknown or repeated parts')
                continue
            if any(part.role != 'content' for part in known):
                errors.append('Summary slide item cites layout-only material')
            if page.compact:
                from .compact_summary import compact_item_errors
                if item.continuation_group:
                    compact_continuations.setdefault(item.continuation_group, []).append(item)
                else:
                    errors.extend(compact_item_errors(item,review,result))
                used.update(item.part_ids)
                key = ((item.continuation_group, item.continuation_index) if item.continuation_group
                       else normalize_quote(item.text))
                if key in copy_seen:
                    errors.append('Summary presentation repeats a finding')
                copy_seen.add(key)
                continue
            if not known or not any(f.source_quote == item.source_quote and f.source_pages == item.source_pages
                                    for part in known for f in part.facts):
                errors.append('Summary slide quote must retain a fact from the complete reading')
            for pid in item.part_ids:
                part = parts[pid]
                # Each referenced part must genuinely contribute evidence.
                if not any(f.source_quote == item.source_quote for f in part.facts):
                    errors.append('Summary slide item claims a part without its evidence')
            used.update(item.part_ids)
            key = normalize_quote(item.text) if not item.continuation_group else (item.continuation_group,item.continuation_index)
            if key in copy_seen and not item.reading_fact_copy:
                errors.append('Summary presentation repeats a finding')
            copy_seen.add(key)
            if known and item.continuation_group:
                continuations.setdefault(item.continuation_group,[]).append(item)
            elif known:
                from .summary_value_binding import publication_value_errors
                errors.extend(publication_value_errors(item, [(p, f) for p in known for f in p.facts
                    if f.source_quote == item.source_quote], result))
                if item.reading_fact_copy and not any(f.text==item.text and f.source_quote==item.source_quote
                        for f in known[0].facts):
                    errors.append('Reading layout changed a model-authored fact')
                errors.extend(fact_errors(item, result, known[0].source_text, known[0].source_page,
                                         literal_reading=item.reading_fact_copy and item.text==item.source_quote))
        supporting = ' '.join(item.source_quote for item in page.items)
        if page.title_source_refs:
            title_keys = [(ref.part_id, ref.fact_index) for ref in page.title_source_refs]
            if (len(set(title_keys)) != len(title_keys) or any(
                    pid not in parts or parts[pid].role != 'content' or index >= len(parts[pid].facts)
                    for pid, index in title_keys)):
                errors.append('Summary slide title cites unknown or repeated source facts')
            else:
                supporting = ' '.join(parts[pid].facts[index].source_quote for pid, index in title_keys)
        if PresentationPlanValidator._numbers(page.title) - PresentationPlanValidator._numbers(supporting):
            errors.append('Summary slide title contains unsupported numbers')
    from .compact_summary import compact_continuation_errors
    errors.extend(compact_continuation_errors(compact_continuations, review, result))
    for group, items in continuations.items():
        ordered = sorted(items,key=lambda item:item.continuation_index)
        first = ordered[0]
        from hashlib import sha256
        if ([item.continuation_index for item in ordered] != list(range(first.continuation_count))
                or sha256(''.join(item.text for item in ordered).encode('utf-8')).hexdigest() != first.continuation_digest
                or any((item.continuation_count,item.continuation_digest) !=
                       (first.continuation_count,first.continuation_digest) for item in ordered)
                or any((item.part_ids,item.label,item.source_quote,item.source_pages) !=
                       (first.part_ids,first.label,first.source_quote,first.source_pages) for item in ordered)):
            errors.append('Invalid Summary continuation provenance')
            continue
        from adaptive_document_agent.models.summary import SummaryFact
        fact = SummaryFact(label=first.label,text=''.join(item.text for item in ordered),
                           source_quote=first.source_quote,source_pages=first.source_pages)
        part = parts[first.part_ids[0]]
        from .summary_value_binding import publication_value_errors
        errors.extend(publication_value_errors(fact, [(parts[pid], f) for pid in first.part_ids
            for f in parts[pid].facts if f.source_quote == fact.source_quote], result))
        if first.reading_fact_copy and not any(f.text==fact.text and f.source_quote==fact.source_quote
                                                for f in part.facts):
            errors.append('Reading layout changed a model-authored fact')
        if fact.text == fact.source_quote:
            errors.extend(fact_errors(fact,result,part.source_text,part.source_page,literal_reading=True))
        else:
            errors.extend(fact_errors(fact,result,part.source_text,part.source_page))
    decisions = {d.part_id: d for d in review.decisions}
    if len(decisions) != len(review.decisions) or set(decisions) != set(parts):
        errors.append('Decide every read Summary part exactly once')
    for pid, decision in decisions.items():
        if not decision.reason.strip() or (decision.decision == 'include') != (pid in used):
            errors.append('Summary include/omit decision does not match rendered evidence: ' + pid)
    from .introduction_audience import audience_part_ids
    try:
        required = audience_part_ids(review)
    except ValueError as exc:
        # A stale audience approval is a blocking validation error, not an
        # exception escaping this list-returning report/export boundary.
        errors.append(str(exc))
        return list(dict.fromkeys(errors))
    if review.audience_part_ids is not None and used - required:
        errors.append('Introduction adds source parts outside its independently reviewed audience selection')
    for part in review.parts:
        if part.id in required and part.id not in used:
            errors.append('Every substantive Summary part must appear in the introduction: ' + part.id)
    if any(p.compact for p in slide_pages) and verify_compact_review:
        from .compact_summary import compact_digest, compact_layout_errors
        digest = compact_digest(slide_pages)
        accepted = False
        for audit in review.plan_audits:
            verdicts = audit.get('compact_semantic_review',{}).get('parts',[])
            if (audit.get('compact_digest')==digest and len(verdicts)==len(required)
                    and audit.get('compact_semantic_review',{}).get('opening_accepted') is True
                    and {v['part_id'] for v in verdicts}==required and all(v['accepted'] for v in verdicts)):
                if review.audience_part_ids is not None:
                    from .introduction_audience import required_meanings, meanings_digest, coverage_errors
                    meanings = required_meanings(review)
                    if (audit.get('required_meanings_digest') != meanings_digest(review)
                            or any(coverage_errors(v, meanings[v['part_id']], slide_pages) for v in verdicts)):
                        continue
                accepted = True
        if not accepted:
            errors.append('Compact Summary lacks an independent complete part-meaning review')
        errors.extend(compact_layout_errors(slide_pages))
    return list(dict.fromkeys(errors))
