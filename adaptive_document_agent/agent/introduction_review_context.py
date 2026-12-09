"""Separate historical drafts and mechanical binding feedback from current copy."""
from collections import Counter
from copy import deepcopy
import re

from adaptive_document_agent.services.source_quotes import normalize_quote


def _copied_part_id(ref, owner):
    """Recognize only a short contiguous insertion/deletion in a stable ID's hex suffix."""
    if ref == owner:
        return True
    prefix, _, digest = owner.rpartition('_')
    p, _, copied = ref.rpartition('_')
    if (not prefix or p != prefix or not re.fullmatch('[0-9a-f]{16}', digest)
            or not re.fullmatch('[0-9a-f]{14,18}', copied)):
        return False
    short, long = sorted((copied, digest), key=len)
    diff = len(long) - len(short)
    return 1 <= diff <= 2 and any(long[:i] + long[i + diff:] == short for i in range(len(short) + 1))


def bind_copied_meaning_ids(verdict, payload):
    """Use unique verbatim current copy and its exact ordinal, never a nearest text or source."""
    bound = verdict.model_copy(deep=True)
    edits = []
    if bound.accepted or bound.selection_digest != payload['current_selection_digest']:
        return bound, edits
    parts = {p['id']: p for p in payload['source']['parts']}
    owners = Counter(p['id'] for p in payload['source']['parts'])
    included = Counter(d['part_id'] for d in payload['decisions'] if d['include'])
    for i, f in enumerate(bound.findings):
        if f.kind != 'meaning' or not f.current_meaning:
            continue
        matches = [r for r in payload['current_meanings'] if r['meaning'] == f.current_meaning]
        if len(matches) != 1:
            continue
        row, = matches
        owner = row['part_id']
        prefix, sep, ordinal = f.meaning_id.rpartition(':')
        if (owners[owner] != 1 or included[owner] != 1 or not sep
                or row['meaning_id'] != f'{owner}:{ordinal}'
                or (f.part_id, f.meaning_id) == (owner, row['meaning_id'])
                or any((ref in parts and ref != owner) or not _copied_part_id(ref, owner)
                       for ref in (f.part_id, prefix))):
            continue
        if f.source_quote and (not normalize_quote(f.source_quote)
                or normalize_quote(f.source_quote) not in normalize_quote(parts[owner]['source_text'])):
            continue
        edits.append(dict(finding_index=i, returned_part_id=f.part_id, returned_meaning_id=f.meaning_id,
                          part_id=owner, meaning_id=row['meaning_id'], semantic_approval=False))
        f.part_id, f.meaning_id = owner, row['meaning_id']
    return bound, edits


def bind_finding_sources(verdict, payload):
    """Materialize explicit empty-quote references without rewriting model judgments.

    Nonempty model quotations still face literal validation. Unknown/ambiguous
    owners and stale meaning IDs remain errors; no nearest source is inferred.
    """
    counts = Counter(part['id'] for part in payload['source']['parts'])
    parts = {part['id']: part for part in payload['source']['parts']}
    bound = verdict.model_copy(deep=True)
    bindings = []
    for index, finding in enumerate(bound.findings):
        if finding.source_quote != '' or counts[finding.part_id] != 1:
            continue
        part = parts[finding.part_id]
        if not normalize_quote(part['source_text']):
            continue
        finding.source_quote = part['source_text']
        bindings.append(dict(finding_index=index, source_part_ref=finding.part_id,
                             binding='complete_owned_source', semantic_approval=False))
    return bound, bindings


def historical_context(meaning_base, inventory_base, resolution, history):
    """Preserve complete historical meaning without presenting it as current copy."""
    from .introduction_audience_review import selection_wire
    return dict(reference_role='historical_preservation_only',
        semantic_approval_for_current_selection=False,
        meaning_revision_base=selection_wire(meaning_base),
        inventory_revision_base=selection_wire(inventory_base),
        meaning_resolution=resolution, prior_bound_reviews=history)


def binding_recheck(verdict, payload, errors):
    """Report exact address/text conflicts, never infer a corrected semantic verdict.

    A matching current ID is only a lookup: it cannot rebind a stale finding to
    changed text or establish that either wording is supported by the source.
    """
    meanings = {row['meaning_id']: row for row in payload['current_meanings']}
    parts = {part['id']: part for part in payload['source']['parts']}
    decisions = {row['part_id']: row for row in payload['decisions']}
    conflicts = []
    for index, finding in enumerate(verdict.findings):
        current = meanings.get(finding.meaning_id)
        part = parts.get(finding.part_id)
        decision = decisions.get(finding.part_id)
        quote = normalize_quote(finding.source_quote)
        conflicts.append(dict(finding_index=index, returned_kind=finding.kind,
            returned_part_id=finding.part_id, returned_meaning_id=finding.meaning_id,
            returned_current_meaning=finding.current_meaning,
            returned_source_quote=finding.source_quote,
            source_part_ref=finding.part_id if part is not None else None,
            exact_current_target=deepcopy(current),
            current_target_owner_matches=current is not None and current['part_id'] == finding.part_id,
            current_target_text_matches=current is not None and current['meaning'] == finding.current_meaning,
            current_part_include=decision['include'] if decision is not None else None,
            current_part_meaning_ids=[row['meaning_id'] for row in payload['current_meanings']
                                      if row['part_id'] == finding.part_id],
            source_quote_is_literal=bool(part and quote and quote in normalize_quote(part['source_text']))))
    return dict(current_selection_digest=payload['current_selection_digest'],
        returned_selection_digest=verdict.selection_digest, binding_errors=list(errors),
        source_quote_contract='empty_references_complete_owned_part; nonempty_must_be_continuous_literal',
        full_source_review_required=True, semantic_approval=False, findings=conflicts)
