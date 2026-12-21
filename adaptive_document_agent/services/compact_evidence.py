"""Keep the original review archive and exact PDF basis inside bounded files."""
import io
import json


def in_notes(result):
    from .slide_budgets import total_file_limit
    requirements = getattr(getattr(result, 'profile', None), 'report_requirements', None)
    return bool(getattr(result, 'decision_edition', None)) or (
        requirements is not None and (total_file_limit(result) is not None or
        any(i.id == 'presentation_control_report' for i in requirements.items)))


def archive(result):
    """The first page carries the complete, independently reproducible evidence index.

    Keep the original linked-brief evidence even when a different selection of
    exhibits has been reviewed for the short edition. Never redirect an old
    exhibit link to a different metric.
    """
    from .presentation_source_appendix import reviewed_appendix
    from .presentation_decision_links import _basis, _reader_items
    from ..agent.linked_decision_brief import exhibit_directory

    reviewed = reviewed_appendix(result)
    passages, links = reviewed if reviewed else ({}, {})
    lines = []
    linked = _reader_items(result)
    directory = exhibit_directory(result) if linked else {}
    source = {p.page_number:p.text for p in result.document.pages}
    for n, item in enumerate(getattr(result.executive_brief, 'items', ()), 1):
        lines.append(f'{n}. {item.label}\n{item.text}')
        if item.analysis_slide_ids:
            lines.append(_basis(item, directory, source))
        if links.get(str(n-1)):
            lines.append('PDF references ' + ', '.join(links[str(n-1)]))
    for name, row in passages.items():
        lines.append(f"{name} (PDF {row['page']})\n{row['text']}")
    if not lines:
        return ''
    # Normalise XML whitespace, including form feeds from PDF text layers.
    return '\n\n'.join(' '.join(line.split()) for line in lines)


def attach_archive(deck, result):
    text = archive(result)
    if text:
        deck.slides[0].notes_slide.notes_text_frame.text += '\n\nSource evidence\n' + text


def check_archive(payload, result):
    from pptx import Presentation
    text = archive(result)
    if not text:
        return
    deck = Presentation(io.BytesIO(payload))
    if not deck.slides[0].notes_slide.notes_text_frame.text.endswith('\n\nSource evidence\n' + text):
        raise ValueError('Saved notes lost a source passage, decision basis or PDF reference.')


def add_index(deck, result, index):
    from .presentation_data_index import index_entries
    entries = index_entries(result, index)
    deck.slides[0].notes_slide.notes_text_frame.text += '\n\nData Index\n' + json.dumps(entries, ensure_ascii=False)
