"""Editorial hierarchy for the reviewed briefing, independent of document subject."""
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

from .fourier_brand import BORDER, DEEP_PURPLE, PRIMARY, WHITE


def style_body(slide, *, introduction=False):
    """Keep the template's master artwork, typography and measured line lengths."""
    if not getattr(slide, '_ada_consulting', False):
        return
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(WHITE)
    for shape in slide.shapes:
        if shape.is_placeholder and shape.placeholder_format.idx in (14, 15, 16):
            # Flush with the text inset of the evidence below. Keep the right
            # edge outside the master logo's clearance zone.
            shape.left = Inches(.65 if introduction else .47)
        if introduction and shape.name == 'brief:heading':
            for paragraph in shape.text_frame.paragraphs:
                paragraph.font.color.rgb = RGBColor.from_string(DEEP_PURPLE)


def row_separator(slide, previous_end, next_start, *, x=.47, width=11.60):
    """Use existing whitespace only, including when a page is tightly fitted."""
    if next_start - previous_end < .08:
        return
    from .pptx_export import _rule
    _rule(slide, x, (previous_end + next_start)/2 - .004, width, .008, BORDER)
    slide.shapes[-1].name = 'briefing:separator'


def table_edges(cell, *, header, subtotal=False, final_row=False):
    """Replace the template's boxed grid with horizontal reading guides."""
    props = cell._tc.get_or_add_tcPr()
    for index, side in enumerate(('lnL', 'lnR', 'lnT', 'lnB')):
        tag = 'a:' + side
        for existing in list(props.findall(qn(tag))):
            props.remove(existing)
        line = OxmlElement(tag)
        ink = None
        if not header:
            if side == 'lnB' and not final_row:
                ink = BORDER
            elif side == 'lnT' and subtotal:
                ink = DEEP_PURPLE
        if ink:
            line.set('w', str(Pt(.75 if side == 'lnT' else .5)))
            fill = OxmlElement('a:solidFill')
            color = OxmlElement('a:srgbClr')
            color.set('val', ink)
            fill.append(color)
            line.append(fill)
        else:
            line.set('w', '0')
            line.append(OxmlElement('a:noFill'))
        props.insert(index, line)


def latest_column(chart):
    """Accent only the last point of a time series, independent of its sign.

    Earlier periods remain editable data points with neutral fill. A change
    in value alone never implies improvement or deterioration.
    """
    series, = chart.series
    points = series.points
    if len(points) < 2:
        return
    for i, point in enumerate(points):
        ink = PRIMARY if i == len(points)-1 else BORDER
        point.format.fill.solid()
        point.format.fill.fore_color.rgb = RGBColor.from_string(ink)
        point.format.line.fill.background()
