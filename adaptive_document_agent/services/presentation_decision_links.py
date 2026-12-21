"""PowerPoint links from each concise finding to its rendered exhibit and literal source basis."""
import io
import json

from .presentation_body_budget import DATA_INDEX_TAG
from .source_quotes import normalize_quote


def _targets(deck, result, slide_id):
    numbers = [n for record in result.presentation_export_trace if record['planned_slide_id']==slide_id
               for n in record['slide_numbers']]
    return [deck.slides[n-1] for n in dict.fromkeys(numbers) if any(
        s.has_chart or s.has_table for s in deck.slides[n-1].shapes)]


def _saved_exhibits(deck):
    """Read the plan-to-page mapping from the serialized file, including folded slides."""
    mapped={}
    marker='\nADA_EXPORT_TRACE_V1\n'
    for slide in deck.slides:
        if not slide.has_notes_slide or not any(s.has_chart or s.has_table for s in slide.shapes):
            continue
        notes=slide.notes_slide.notes_text_frame.text
        try:
            if marker in notes:
                record=json.loads(notes.rsplit(marker,1)[-1])
            else:
                record=json.loads(notes)['ADA_EXPORT_TRACE_V1']
        except (ValueError,TypeError,KeyError):
            continue
        keys=dict.fromkeys(r['planned_slide_id'] for r in record.get('co_located_scopes',[record]))
        for key in keys:
            mapped.setdefault(key,[]).append(slide)
    return mapped


def _basis(item, directory, source):
    sections=[]
    for key in item.analysis_slide_ids:
        exhibit=directory[key]
        lines=[exhibit['title']]
        for row in exhibit['rows']:
            unit=' '.join(dict.fromkeys(str(x) for x in (row['currency'],row['unit']) if x))
            fields=[row['measure'],row['period'],row['value'],unit]
            if not row.get('plotted',True):
                fields.append('supporting observation')
            if row['scale'] not in (None,1):
                fields.append(f"unit multiplier {row['scale']:g}")
            if row['assurance'] in ('audited','unaudited'):
                fields.append(row['assurance'])
            else:
                fields.append('assurance unconfirmed')
            fields.append('PDF '+', '.join(map(str,row['pdf_pages'])))
            lines.append(' · '.join(str(x) for x in fields if x))
        sections.append('\n'.join(lines))
    for q in item.evidence:
        if normalize_quote(q.text) not in normalize_quote(source.get(q.page,'')):
            raise ValueError('A linked finding cites text missing from its original PDF page.')
        sections.append(f'PDF {q.page}\n'+' '.join(q.text.split()))
    return '\n\n'.join(sections)


def _reader_items(result):
    return [(i,item) for i,item in enumerate(getattr(result.executive_brief,'items',[]),1)
            if item.analysis_slide_ids]


def render_decision_links(deck,result):
    if getattr(result, 'decision_edition', None):
        return  # The edition has its own independently verified exhibit links.
    from .compact_evidence import in_notes
    from pptx.util import Pt
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from .pptx_export import _add_text_pages,_text,FOURIER_PURPLE
    from ..agent.linked_decision_brief import exhibit_directory
    items=_reader_items(result)
    if not items:
        return
    directory=exhibit_directory(result)
    source={p.page_number:p.text for p in result.document.pages}
    body=list(deck.slides)
    bars={}
    for index,item in items:
        owner=next(((s,shape) for s in body for shape in s.shapes if shape.has_text_frame
                    and shape.name in ('brief:heading','brief:body') and
                    (shape.text==item.label or shape.text.startswith(item.label+' — '))),None)
        if owner is None:
            raise ValueError(f'Cannot find linked decision heading {item.label!r}.')
        slide,heading=owner
        targets=[(key,k,s) for key in item.analysis_slide_ids for k,s in enumerate(_targets(deck,result,key),1)]
        if {key for key,_,_ in targets}!=set(item.analysis_slide_ids):
            raise ValueError('A linked decision exhibit has no rendered chart or editable table.')
        start=len(deck.slides)
        if not in_notes(result):
            _add_text_pages(deck,f'Evidence · {item.label}',_basis(item,directory,source),
                            sorted({q.page for q in item.evidence}),verbatim=True)
        basis=deck.slides[0 if in_notes(result) else start]
        for n in range(start,len(deck.slides)):
            detail=deck.slides[n]
            detail.element.cSld.set('name',DATA_INDEX_TAG)
            for shape in detail.shapes:
                if shape.name=='narrative:body':
                    shape.name=f'decision-basis:{index}'
        if heading.click_action.target_slide is None:
            heading.click_action.target_slide=targets[0][2]
        paragraph=bars.get(slide.slide_id)
        if paragraph is None:
            # The Fourier master owns the copyright at left and the page number at right.
            shape=_text(slide,'',1.4,deck.slide_height.inches-.57,deck.slide_width.inches-2.9,.20,
                        size=9,color=FOURIER_PURPLE)
            shape.name='decision:links'
            paragraph=shape.text_frame.paragraphs[0]
            bars[slide.slide_id]=paragraph
        paragraph.add_run().text=f'    {index}. '
        for j,(key,k,target) in enumerate([*targets,('basis',1,basis)]):
            run=paragraph.add_run()
            run.text=(('Cover notes' if in_notes(result) else 'Source basis') if key=='basis'
                      else 'Chart' if len(targets)==1 else f'Chart {j+1}')+'   '
            run.font.size=Pt(9)
            run.font.underline=True
            link=run._r.get_or_add_rPr().add_hlinkClick(slide.part.relate_to(target.part,RT.SLIDE))
            link.set('action','ppaction://hlinksldjump')
            link.set('tooltip',f'decision:{index}:{key}:{k}')


def verify_decision_links(payload,result):
    if getattr(result, 'decision_edition', None):
        from .decision_render import verify_saved
        return verify_saved(payload, result)
    from .compact_evidence import in_notes
    from pptx import Presentation
    from pptx.oxml.ns import qn
    from ..agent.linked_decision_brief import exhibit_directory
    items=_reader_items(result)
    if not items:
        return
    deck=Presentation(io.BytesIO(payload))
    appendix,details,found={},{},{}
    for slide in deck.slides:
        for shape in slide.shapes:
            if shape.name.startswith('decision-basis:'):
                index=int(shape.name.split(':')[-1])
                if slide.element.cSld.get('name')!=DATA_INDEX_TAG:
                    raise ValueError('Source basis must remain in the appendix.')
                appendix.setdefault(index,slide.part)
                details.setdefault(index,[]).append(shape.text)
            if shape.name=='decision:links':
                for link in shape._element.xpath('.//a:hlinkClick'):
                    key=link.get('tooltip')
                    if key in found:
                        raise ValueError('A decision link has a duplicate identity.')
                    found[key]=slide.part.related_part(link.get(qn('r:id')))
    expected={}
    mapped=_saved_exhibits(deck)
    directory=exhibit_directory(result)
    source={p.page_number:p.text for p in result.document.pages}
    for i,item in items:
        if in_notes(result):
            basis = normalize_quote(_basis(item, directory, source))
            if basis not in normalize_quote(deck.slides[0].notes_slide.notes_text_frame.text):
                raise ValueError('Decision basis missing from cover notes.')
            appendix[i] = deck.slides[0].part
        elif i not in appendix or normalize_quote(''.join(details[i]))!=normalize_quote(_basis(item,directory,source)):
            raise ValueError('Exported evidence basis differs from its chart rows or original quotations.')
        expected[f'decision:{i}:basis:1']=appendix[i]
        for key in item.analysis_slide_ids:
            targets=mapped.get(key,[])
            if not targets:
                raise ValueError('The linked chart/table is absent from the saved file.')
            for k,target in enumerate(targets,1):
                expected[f'decision:{i}:{key}:{k}']=target.part
    if found!=expected:
        raise ValueError('A saved decision link does not open the correct chart or original source basis.')
