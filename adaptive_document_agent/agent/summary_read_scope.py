"""Limit each corrective read to the original, still editable source ranges."""
import json

from .prompting import untrusted_document_message


class TargetedReadScopeError(ValueError):
    """A proposal crossed a protected boundary inside a known source block."""


def targeted_source_messages(source_messages, blocks, ranges, *, scoped=False, layout=()):
    """Keep source text out of the request unless its ownership may be changed.

    The full audit stays local. In particular, never echo an earlier proposal
    across the gap between two editable spans in the same block.
    """
    excerpts = (_scoped_excerpts(blocks, ranges, layout) if scoped
                else _numbered_excerpts(blocks, ranges))
    return [message for message in source_messages if message['role'] == 'system'] + [
        untrusted_document_message(json.dumps(excerpts, ensure_ascii=False))]


def _scoped_excerpts(blocks, ranges, layout):
    from .summary_protocol import fragment_ref, source_payload

    excerpts = source_payload(blocks, ranges)
    if not layout:
        return excerpts
    by_id = {b.id: b for b in blocks}
    allowed = {(item['block_id'], fragment_ref(by_id[item['block_id']], row['line'])): row['allowed_roles']
               for item in layout if item['block_id'] in by_id for row in item['lines']}
    for excerpt in excerpts:
        hints = {ref: roles for ref, _ in excerpt['fragments']
                 if (roles := allowed.get((excerpt['block_id'], ref)))}
        if hints:
            excerpt['allowed_roles'] = hints
    return excerpts


def _numbered_excerpts(blocks, ranges):
    """Compatibility with previously recorded numbered-source requests."""
    excerpts = []
    for block in blocks:
        selected = [span for span in ranges if span['block_id'] == block.id]
        if not selected:
            continue
        excerpts.append(dict(block_id=block.id, page=block.page,
            allowed_ranges=[dict(start_line=s['start_line'], end_line=s['end_line']) for s in selected],
            lines=[[n, line] for n, line in enumerate(block.text.splitlines(keepends=True), 1)
                   if any(s['start_line'] <= n <= s['end_line'] for s in selected)]))
    return excerpts
