"""Render inspected source passages and link the relevant conclusions to them."""
import json
import re

from .presentation_body_budget import DATA_INDEX_TAG
from .source_appendix import CONTRACT, verified_appendix


def reviewed_appendix(result):
    if result.executive_brief is None:
        return
    issue = next((w for w in reversed(result.validation_warnings)
                  if w.code in {'source_integration_review', 'source_integration_unresolved'}), None)
    if not issue or issue.code != 'source_integration_review':
        return
    audit = json.loads(issue.message)
    if audit.get('contract') != CONTRACT:
        return
    from ..agent.source_integration_review import _fingerprint
    if audit.get('fingerprint')!=_fingerprint(result,result.executive_brief):
        return
    return verified_appendix(result, audit)


def render_source_appendix(presentation, result):
    from .compact_evidence import in_notes, attach_archive
    if in_notes(result):
        return attach_archive(presentation, result)
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.util import Pt
    from .pptx_export import _add_text_pages

    reviewed = reviewed_appendix(result)
    if reviewed is None:
        return
    passages, bindings = reviewed
    body_slides = list(presentation.slides)
    targets = {}
    for key, row in passages.items():
        first = len(presentation.slides)
        body = '\n\n'.join(' '.join(p.split()) for p in re.split(r'\n\s*\n', row['text'].strip()))
        _add_text_pages(presentation, f'Source appendix · {key}', body, [row['page']], verbatim=True)
        targets[key] = presentation.slides[first]
        for i in range(first, len(presentation.slides)):
            slide = presentation.slides[i]
            slide.element.cSld.set('name', DATA_INDEX_TAG)
            for shape in slide.shapes:
                if shape.name == 'narrative:body':
                    shape.name = 'source-verbatim:' + key
    by_slide = {}
    for index, refs in bindings.items():
        label = result.executive_brief.items[int(index)].label
        for slide in body_slides:
            matches = [shape for shape in slide.shapes if shape.has_text_frame
                       and shape.name in {'brief:heading', 'brief:body'}
                       and (shape.text == label or shape.text.startswith(label + ' — '))]
            if matches:
                matches[0].click_action.target_slide = targets[refs[0]]
                by_slide.setdefault(slide.slide_id, []).extend(refs)
                break
        else:
            raise ValueError(f'Cannot locate the rendered conclusion for supplementary references: {label}')
    for slide in body_slides:
        refs = by_slide.get(slide.slide_id)
        if not refs:
            continue
        footer = next((shape for shape in slide.shapes if shape.has_text_frame and
                       shape.text.startswith('Source:')), None)
        if footer is None:
            raise ValueError('Supplementary references have no visible conclusion source footer.')
        footer.name = 'source-appendix:links'
        paragraph = footer.text_frame.paragraphs[0]
        paragraph.add_run().text = '    |    Appendix'
        for ref in dict.fromkeys(refs):
            run = paragraph.add_run()
            run.text = '  ' + ref
            run.font.size = Pt(9)
            run.font.underline = True
            link = run._r.get_or_add_rPr().add_hlinkClick(
                slide.part.relate_to(targets[ref].part, RT.SLIDE))
            link.set('action', 'ppaction://hlinksldjump')


def verify_exported_appendix(payload, result):
    from .compact_evidence import in_notes, check_archive
    if in_notes(result):
        return check_archive(payload, result)
    import io
    from pptx import Presentation
    from pptx.oxml.ns import qn

    reviewed = reviewed_appendix(result)
    if reviewed is None:
        return
    passages, bindings = reviewed
    deck = Presentation(io.BytesIO(payload))
    recovered, targets, links = {}, {}, {}
    for slide in deck.slides:
        for shape in slide.shapes:
            if shape.name.startswith('source-verbatim:'):
                if slide.element.cSld.get('name') != DATA_INDEX_TAG:
                    raise ValueError('A source passage is outside the source appendix.')
                key = shape.name.removeprefix('source-verbatim:')
                recovered.setdefault(key, []).append(shape.text)
                targets.setdefault(key, slide.part)
            if shape.name == 'source-appendix:links':
                for run in shape.text_frame.paragraphs[0].runs:
                    for link in run._r.xpath('.//a:hlinkClick'):
                        ref = run.text.strip()
                        links.setdefault(ref, []).append(slide.part.related_part(link.get(qn('r:id'))))
    if set(recovered) != set(passages) or any(' '.join(''.join(recovered[key]).split()) !=
            ' '.join(row['text'].split()) for key, row in passages.items()):
        raise ValueError('Saved PowerPoint does not preserve the complete original supplementary passages.')
    if set(links) != {ref for refs in bindings.values() for ref in refs} or any(
            target != targets[ref] for ref, parts in links.items() for target in parts):
        raise ValueError('A saved conclusion hyperlink does not resolve to its cited passage.')
