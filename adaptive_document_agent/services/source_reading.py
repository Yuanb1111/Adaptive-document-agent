"""Local source slides for reading the PDF when an analysis cannot be published."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re

import pymupdf
from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor

from adaptive_document_agent.extraction.pdf_parser import PDFParser, PDFValidationError
from .fourier_brand import MUTED, PRIMARY, TEXT
from .pptx_export import BUNDLED_TEMPLATE_PATH, _base_slide
from .presentation_visual_qa import verify_presentation
from .text_capacity import wrap_copy


def _plain(text):
    return ' '.join(re.sub(r'[\x00-\x08\x0b-\x1f\ud800-\udfff]', ' ', text).split())


def _select(doc, pages, limit):
    """Use the supplied page order or the PDF's own sections. No topic classification."""
    outline = {}
    for level, title, page in doc.get_toc():
        if level == 1 and 1 <= page <= len(doc) and _plain(title):
            outline.setdefault(page, _plain(title))
    if pages is not None:
        selected = list(dict.fromkeys(pages))
        if not selected or len(selected)>limit or any(type(n) is not int or not 1<=n<=len(doc) for n in selected):
            raise ValueError('Select valid physical PDF pages within the slide budget.')
    elif len(outline)>1:
        numbers = sorted(outline)
        # Keep the longest sections when the index cannot fit every bookmark.
        spans = {n:end-n for n,end in zip(numbers,numbers[1:]+[len(doc)+1])}
        selected = sorted(sorted(numbers,key=lambda n:-spans[n])[:limit])
    else:
        count = min(limit,len(doc))
        selected = [1+round(i*(len(doc)-1)/max(1,count-1)) for i in range(count)]
    return [(n,outline.get(max((p for p in outline if p<=n),default=0),f'PDF {n}')) for n in selected]


def _excerpt(page, section):
    """Use a contiguous source block or complete sentences. Never splice cells or shorten figures."""
    previous = ''
    first = None
    for block in page.get_text('blocks', sort=True):
        if block[6]!=0:
            continue
        text = _plain(block[4])
        label,previous = previous,''
        if ('\n' not in block[4].strip() and 6<=len(text)<=100 and text!=section
                and (text.isupper() or text.istitle()) and sum(c.isalpha() for c in text)>=6):
            previous = text
            continue
        if len(text)<65 or '�' in text or sum(c.isalpha() for c in text)<len(text)*.45:
            continue
        if text[0].islower() or not re.search(r'[。！？.!?][”’\)"]?$',text):
            continue
        if len(wrap_copy(text,7.1,18))>11:
            ends = [m.end() for m in re.finditer(r'[。！？]|[.!?](?=\s)',text[:850])
                    if not re.search(r'\b(?:[A-Z]|Mr|Mrs|Ms|Dr|Inc|Ltd|Co)\.$',text[:m.end()])]
            text = next((text[:end] for end in reversed(ends)
                         if end>=75 and len(wrap_copy(text[:end],7.1,18))<=11),'')
        if text and label:
            return label,text
        if text and not first:
            first = text
    return section,first or ''


def _label(slide, name, text, x, y, width, height, size, color=TEXT, bold=False):
    """Use literal PDF text. Do not pass source material to editorial cleaning rules."""
    shape = slide.shapes.add_textbox(*map(Inches,(x,y,width,height)))
    shape.name = name
    frame = shape.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.word_wrap = True
    paragraph = frame.paragraphs[0]
    paragraph.text = text
    paragraph.line_spacing = 1.13
    paragraph.font.name = 'Arial'
    paragraph.font.size = Pt(size)
    paragraph.font.bold = bold
    paragraph.font.color.rgb = RGBColor.from_string(color)
    return shape


def _picture(slide, page, name, x, y, width, height, clip=None):
    rect = clip or page.rect
    if rect.is_empty or not 0 < max(rect.width,rect.height) <= 100000:
        raise PDFValidationError('Cannot render this PDF page safely.')
    scale = 1400/max(rect.width,rect.height)
    image = page.get_pixmap(matrix=pymupdf.Matrix(scale,scale), clip=rect, alpha=False, annots=False)
    factor = min(width/image.width,height/image.height)
    w,h = image.width*factor,image.height*factor
    payload = image.tobytes('png')
    shape = slide.shapes.add_picture(BytesIO(payload),*map(Inches,(x+(width-w)/2,y+(height-h)/2,w,h)))
    shape.name = name
    return sha256(payload).hexdigest()


def _compose(pdf, digest, title, pages, limit):
    deck = Presentation(BUNDLED_TEMPLATE_PATH)
    for id_ in list(deck.slides._sldIdLst):
        deck.part.drop_rel(id_.rId)
        deck.slides._sldIdLst.remove(id_)
    selected = _select(pdf,pages,limit-1)
    name = _plain(Path(title).stem) or 'PDF'
    if len(wrap_copy(name,8.7,32))>1:
        name = 'PDF'
    index = _base_slide(deck,name,'Source excerpts  /  Original PDF pages',measured_copy=True)
    _label(index,'notice','Reading copy only. Select a section to open the cited page.',.45,1.47,11,.36,15,MUTED)
    index.notes_slide.notes_text_frame.text = 'PDF SHA-256 '+digest
    entries = []
    for i,(number,section) in enumerate(selected):
        page = pdf[number-1]
        section,snippet = _excerpt(page,section)
        headings = wrap_copy(section,8.6,32)
        heading = section if len(headings)==1 else headings[0].rstrip()+'…'
        slide = _base_slide(deck,heading,measured_copy=True)
        _label(slide,'position',f'PDF {number}  /  {len(pdf)}',.46,1.23,6.9,.35,15,PRIMARY,True)
        original = _picture(slide,page,'original',7.96,.98,4.08,5.35)
        detail = None
        if snippet:
            size = next(size for size in (24,22,20,18) if len(wrap_copy(snippet,7.1,size))*size*1.25<=260)
            _label(slide,'excerpt',snippet,.46,1.89,7.21,3.99,size)
        else:
            # A scan or table remains an image. Show a larger detail alongside the full original.
            r = page.rect
            clip = pymupdf.Rect(r.x0,r.y0,r.x1,min(r.y1,r.y0+.57*r.width))
            detail = _picture(slide,page,'detail',.46,1.76,7.15,4.24,clip)
        back = _label(slide,'index','Source index',.46,6.22,2,.26,12,PRIMARY,True)
        back.click_action.target_slide = index
        slide.notes_slide.notes_text_frame.text = f'PDF {number}\n{section}\n{digest}\n\n'+_plain(page.get_text())[:16000]
        x = .46 + 5.95*(i//10)
        y = 2.00 + .43*(i%10)
        _label(index,'page',str(number),x,y,.63,.32,14,PRIMARY,True)
        labels = wrap_copy(section,4.54,14)
        caption = section if len(labels)==1 else labels[0].rstrip()+'…'
        link = _label(index,'section',caption,x+.69,y,4.94,.34,14)
        link.click_action.target_slide = slide
        entries.append((number,snippet,original,detail))
    stream = BytesIO()
    deck.save(stream)
    return stream.getvalue(),entries


def _verify(payload,entries):
    deck = Presentation(BytesIO(payload))
    if not entries or len(deck.slides)!=1+len(entries):
        raise ValueError('The saved source index is incomplete.')
    index = deck.slides[0]
    links = [s for s in index.shapes if s.name=='section']
    for slide,link,(number,text,original,detail) in zip(list(deck.slides)[1:],links,entries,strict=True):
        shapes = {s.name:s for s in slide.shapes}
        if (link.click_action.target_slide!=slide or shapes['index'].click_action.target_slide!=index
                or not shapes['position'].text.startswith(f'PDF {number}  /')
                or sha256(shapes['original'].image.blob).hexdigest()!=original
                or text and shapes['excerpt'].text!=text
                or detail and sha256(shapes['detail'].image.blob).hexdigest()!=detail):
            raise ValueError('A source image, literal excerpt or navigation link changed.')


def export_source_copy(raw: bytes, *, title='PDF', pages=None, limit=20, renderer=None):
    """Produce a distinct local reference file. This is never a completed analysis."""
    if not 2<=limit<=20:
        raise ValueError('A reading copy needs an index and at least one source page.')
    PDFParser()._validate_bytes(raw)
    with pymupdf.open(stream=raw,filetype='pdf') as pdf:
        if pdf.needs_pass or not len(pdf):
            raise PDFValidationError('An unlocked PDF with readable pages is required.')
        payload,entries = _compose(pdf,sha256(raw).hexdigest(),title,pages,limit)
    result = verify_presentation(payload,renderer=renderer)
    _verify(result.payload,entries)
    return result
