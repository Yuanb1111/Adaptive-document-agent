"""Native summary layouts that rearrange complete reviewed copy, never its meaning.

The writer can select semantic structure during its existing authoring request.
Older accepted drafts receive only lossless punctuation-based paragraph breaks.
No metric, date, caption, relationship or graphical assertion is inferred here.
"""
import re

from pptx.util import Pt

from adaptive_document_agent.models.summary_display import SummaryDisplay
from .fourier_brand import WHITE
from .presentation_brief import BODY_PT, HEADING_PT, LINE_HEIGHT_FACTOR, BriefItem, _copy_height, _heading_height


def summary_brief_items(result, page):
    """Reuse approved/localized copy and carry optional writer-selected structure."""
    from .localized_summary_copy import summary_item_copy, localized_label
    items = []
    for index, item in enumerate(page.items):
        text = summary_item_copy(result, page, index)
        from .summary_display_copy import summary_display
        display = summary_display(item, text)
        items.append(BriefItem(localized_label(result, item.label), text, item.source_pages, display=display))
    return items


def display_segments(text, display=None):
    """Return exact contiguous text slices; malformed anchors cannot change copy."""
    anchors = display.break_after if display else []
    ends, start = [], 0
    for anchor in anchors:
        if (not anchor or len(anchor) > 160 or text.count(anchor) != 1
                or (offset := text.find(anchor, start)) < 0):
            ends = []
            break
        end = offset + len(anchor)
        if end < len(text) and not text[end].isspace():
            ends = []
            break
        ends.append(end)
        start = end
    if not ends:
        # Sentence boundaries provide whitespace only, not semantic labels.
        # Keep parenthetical qualifications attached to the same assertion.
        depth = 0
        for match in re.finditer(r'[()]|[.!?。！？](?:\s+|(?=[\u3400-\u9fff]))', text):
            token = match.group()
            if token == '(':
                depth += 1
            elif token == ')':
                depth = max(0, depth - 1)
            elif not depth:
                previous = text[:match.start()].rsplit(None, 1)[-1:]
                # Compact initials and abbreviations retain their sentence.
                if previous and re.fullmatch(r'(?:[A-Z]|Mr|Mrs|Ms|Dr|Prof|No|vs)', previous[0]):
                    continue
                ends.append(match.end())
    ends = sorted(set([0, *ends, len(text)]))
    pieces = [text[left:right] for left, right in zip(ends, ends[1:]) if text[left:right]]
    # A trailing whitespace-only piece belongs to the preceding assertion.
    if len(pieces) > 1 and not pieces[-1].strip():
        pieces[-2] += pieces.pop()
    return pieces or [text]


def _column_geometry(parts, width, capacity, *, gaps=(.12, .08, .04), size=BODY_PT):
    """Measure all breaks before drawing, retaining author reading order."""
    heights = [_copy_height(text, width, size) + .02 for text in parts]
    for gap in gaps:
        used = sum(heights) + gap * max(0, len(parts) - 1)
        if used <= capacity + 1e-6:
            return heights, used, gap
    return None


def _columns(parts, width, capacity, *, gaps=(.12, .08, .04), size=BODY_PT):
    gap = .44
    col_width = (width - gap) / 2
    choices = []
    for split in range(1, len(parts)):
        left = _column_geometry(parts[:split], col_width, capacity, gaps=gaps, size=size)
        right = _column_geometry(parts[split:], col_width, capacity, gaps=gaps, size=size)
        if left and right:
            choices.append((max(left[1], right[1]), abs(left[1] - right[1]), split, left, right))
    if not choices:
        return None
    _, _, split, left, right = min(choices)
    return [(0, col_width, parts[:split], left[0], left[2]),
            (col_width + gap, col_width, parts[split:], right[0], right[2])]


def _reading_columns(parts, width, capacity, size):
    """Balance long prose at whole sentence boundaries without inserting copy."""
    if len(parts) < 3 or sum(map(len,parts)) < 600:
        return None
    usable = width - .38
    choices = []
    total = sum(map(len,parts))
    for index in range(1, len(parts)):
        left, right = ''.join(parts[:index]), ''.join(parts[index:])
        fraction = len(left)/total
        if not .30 <= fraction <= .70:
            continue
        for ratio in (.40,.425,.45,.475,.50,.525,.55,.575,.60):
            if abs(fraction-ratio) > .10:
                continue
            a,b = usable*ratio,usable*(1-ratio)
            h1,h2 = _copy_height(left,a,size)+.02, _copy_height(right,b,size)+.02
            if max(h1,h2) <= capacity:
                score = (max(h1,h2),abs(h1-h2),abs(.5-ratio))
                choices.append((score, [(0,a,[left],[h1],0),(a+.38,b,[right],[h2],0)]))
    return min(choices,key=lambda c:c[0])[1] if choices else None


def _render_pair_panels(slide, items, top, width, capacity):
    """Group two independent authored items visually, without linking their meanings."""
    from .pptx_export import _text, _rule, FOURIER_DARK, FOURIER_PURPLE
    gap, padding = .36, .20
    panel_width = (width - gap) / 2
    text_width = panel_width - padding * 2 - .04
    plans = []
    for item in items:
        heading_height = _heading_height(item.title, text_width)
        body_capacity = capacity - padding * 2 - heading_height - .10
        parts = display_segments(item.text, item.display)
        geometry = _column_geometry(parts, text_width, body_capacity)
        if geometry is None:
            return False
        plans.append((item, heading_height, parts, geometry))
    for index, (item, heading_height, parts, geometry) in enumerate(plans):
        x = .65 + index * (panel_width + gap)
        text_x = x + padding + .04
        # Capacity is a fit limit, not the height of a content card. Each
        # independent item keeps its own measured copy and bottom padding.
        panel_height = padding * 2 + heading_height + .10 + geometry[1]
        if getattr(slide, '_ada_consulting', False):
            from .decision_style import row_separator
            text_x = x
            row_separator(slide, top + padding + heading_height, top + padding + heading_height + .10,
                          x=text_x, width=text_width)
        else:
            _rule(slide, x, top, panel_width, panel_height, WHITE)
            slide.shapes[-1].name = 'summary:panel'
            _rule(slide, x, top, .035, panel_height, FOURIER_PURPLE)
            slide.shapes[-1].name = 'summary:accent'
        y = top + padding
        heading = _text(slide, item.title, text_x, y, text_width, heading_height,
                        size=HEADING_PT, bold=True, color=FOURIER_PURPLE)
        heading.name = 'brief:heading'
        heading.text_frame.paragraphs[0].line_spacing = Pt(HEADING_PT * LINE_HEIGHT_FACTOR)
        y += heading_height + .10
        heights, _, gap_y = geometry
        for text, height in zip(parts, heights):
            body = _text(slide, text, text_x, y, text_width, height,
                         size=BODY_PT, color=FOURIER_DARK)
            body.name = 'brief:body'
            for paragraph in body.text_frame.paragraphs:
                paragraph.line_spacing = Pt(BODY_PT * LINE_HEIGHT_FACTOR)
            y += height + gap_y
    return True


def _render_pair_columns(slide, items, top, width, capacity, *, size=BODY_PT, join_sentences=False):
    """Measure unequal columns at their actual type size before drawing either one."""
    from .pptx_export import _text, FOURIER_DARK, FOURIER_PURPLE
    gap = .44
    for ratio in (.5, .55, .6, .625, .65, .45, .4, .375, .35):
        widths = ((width - gap) * ratio, (width - gap) * (1 - ratio))
        plans = []
        for item, column_width in zip(items, widths):
            heading = _heading_height(item.title, column_width)
            parts = [item.text] if join_sentences else display_segments(item.text, item.display)
            geometry = _column_geometry(parts, column_width, capacity - heading - .08, size=size)
            if geometry is None:
                break
            plans.append((item, column_width, heading, parts, geometry))
        if len(plans) == 2:
            break
    else:
        return False
    x = .65
    for item, column_width, heading_height, parts, geometry in plans:
        heading = _text(slide, item.title, x, top, column_width, heading_height,
                        size=HEADING_PT, bold=True, color=FOURIER_PURPLE)
        heading.name = 'brief:heading'
        heading.text_frame.paragraphs[0].line_spacing = Pt(HEADING_PT * LINE_HEIGHT_FACTOR)
        y = top + heading_height + .08
        heights, _, gap_y = geometry
        for text, height in zip(parts, heights):
            body = _text(slide, text, x, y, column_width, height, size=size, color=FOURIER_DARK)
            body.name = 'brief:body'
            for paragraph in body.text_frame.paragraphs:
                paragraph.line_spacing = Pt(size * LINE_HEIGHT_FACTOR)
            y += height + gap_y
        x += column_width + gap
    return True


def render_structured_profile_group(presentation, title, items, *, notes='', compact_pair=False):
    """Keep each item's supported structure local within a multi-item page.

    Separate source assertions never acquire a shared chronology or relationship
    because they happen to occupy the same slide. If the complete native groups
    do not fit, the caller retains its established complete-copy pagination.
    """
    if len(items) == 1:
        return render_structured_profile(presentation, title, items[0], notes=notes)
    from .slide_compositor import _base
    from .pptx_export import _source_footer, _text, _rule, FOURIER_DARK, FOURIER_MUTED, FOURIER_PURPLE

    slide, top = _base(presentation, title, '')
    width = presentation.slide_width.inches - 1.3
    capacity = presentation.slide_height.inches - 1.28 - top
    flexible_paragraphs = compact_pair and all(not item.display or
        (item.display.layout in {'paragraphs', 'comparison'} and not item.display.break_after)
        for item in items)
    if len(items) == 2 and (_render_pair_panels(slide, items, top, width, capacity)
                           or _render_pair_columns(slide, items, top, width, capacity)
                           or (flexible_paragraphs and any(_render_pair_columns(
                               slide, items, top, width, capacity, size=size, join_sentences=True)
                               for size in (BODY_PT, 15, 14)))):
        pages = sorted({page for item in items for page in item.pages})
        _text(slide, _source_footer(pages), .55, presentation.slide_height.inches - .82,
              presentation.slide_width.inches - 1.1, .20, size=9, color=FOURIER_MUTED)
        full_copy = '\n\n'.join(item.title + '\n' + item.text for item in items)
        slide.notes_slide.notes_text_frame.text = '\n\n'.join(value for value in (notes, full_copy) if value)
        return slide
    selected = None
    for paragraph_gap, item_gap in ((.12, .20), (.08, .14), (.04, .10)):
        plans, total = [], 0
        for item in items:
            parts = display_segments(item.text, item.display)
            layout = item.display.layout if item.display else 'paragraphs'
            heading = _heading_height(item.title, width)
            columns = (_columns(parts, width, capacity, gaps=(paragraph_gap,))
                       if layout in {'comparison', 'relationship', 'key_metrics'} else None)
            if columns is None:
                inset = .34 if layout == 'timeline' else 0
                single = _column_geometry(parts, width - inset, capacity, gaps=(paragraph_gap,))
                if single is None:
                    plans = []
                    break
                columns = [(inset, width - inset, parts, single[0], single[2])]
            body_height = max(sum(heights) + gap * max(0, len(copy) - 1)
                              for _, _, copy, heights, gap in columns)
            height = heading + (.08 if heading else 0) + body_height
            plans.append((item, layout, heading, columns, height))
            total += height
        if plans and total + item_gap * (len(plans) - 1) <= capacity + 1e-6:
            selected = plans, item_gap
            break
    # Retry only pairs marked for body fitting after a measured overflow.
    # Keep the normal body size and respect authored breaks and structures.
    if (selected is None and len(items) == 2 and not compact_pair
            and all(item.display and item.display.fit_body and item.display.layout == 'paragraphs'
                    and not item.display.break_after for item in items)
            and _render_pair_columns(slide, items, top, width, capacity, join_sentences=True)):
        # The column renderer already placed the complete items. Use the
        # group's normal footer and evidence notes below.
        selected = [], 0
    if selected is None:
        slide_id = presentation.slides._sldIdLst[-1]
        presentation.part.drop_rel(slide_id.rId)
        presentation.slides._sldIdLst.remove(slide_id)
        return None
    plans, item_gap = selected
    cursor = top
    for item, layout, heading_height, columns, height in plans:
        if item.title:
            heading = _text(slide, item.title, .65, cursor, width, heading_height,
                            size=HEADING_PT, bold=True, color=FOURIER_PURPLE)
            heading.name = 'brief:heading'
            heading.text_frame.paragraphs[0].line_spacing = Pt(HEADING_PT * LINE_HEIGHT_FACTOR)
        body_top = cursor + heading_height + (.08 if heading_height else 0)
        for x, column_width, copy, heights, gap_y in columns:
            y = body_top
            for text, body_height in zip(copy, heights):
                if layout == 'timeline':
                    _rule(slide, .69, y + .04, .035, max(.12, body_height - .08), FOURIER_PURPLE)
                body = _text(slide, text, .65 + x, y, column_width, body_height,
                             size=BODY_PT, color=FOURIER_DARK)
                body.name = 'brief:body'
                for paragraph in body.text_frame.paragraphs:
                    paragraph.line_spacing = Pt(BODY_PT * LINE_HEIGHT_FACTOR)
                y += body_height + gap_y
        cursor += height + item_gap
    pages = sorted({page for item in items for page in item.pages})
    _text(slide, _source_footer(pages), .55, presentation.slide_height.inches - .82,
          presentation.slide_width.inches - 1.1, .20, size=9, color=FOURIER_MUTED)
    full_copy = '\n\n'.join(item.title + '\n' + item.text for item in items)
    slide.notes_slide.notes_text_frame.text = '\n\n'.join(value for value in (notes, full_copy) if value)
    return slide


def render_structured_profile(presentation, title, item, *, notes='', reading_columns=False):
    """Render one complete authored item as editable, readable text groups.

    The same geometry guard used for all structures rejects arrangements that
    would need clipping, smaller fonts or an additional unbudgeted slide. The
    caller then uses its established complete-copy pagination unchanged.
    """
    from .slide_compositor import _base
    from .pptx_export import _source_footer, _text, FOURIER_DARK, FOURIER_MUTED, FOURIER_PURPLE

    parts = display_segments(item.text, item.display)
    slide, top = _base(presentation, title, '')
    width = presentation.slide_width.inches - 1.3
    heading_height = _heading_height(item.title, width)
    y = top + heading_height + .12
    capacity = presentation.slide_height.inches - 1.28 - y
    layout = item.display.layout if item.display else 'paragraphs'
    # Punctuation alone never assigns chronology, causal links or categories.
    # Explicit semantic structures only influence arrangement of existing copy.
    use_columns = layout in {'comparison', 'relationship', 'key_metrics'} or (
        layout == 'paragraphs' and len(parts) >= 3 and len(item.text) >= 600)
    columns = _columns(parts, width, capacity) if use_columns else None
    body_pt = BODY_PT
    if (reading_columns and columns is None and layout == 'paragraphs' and item.display and not item.display.break_after
            and len(parts) >= 3 and len(item.text) >= 600):
        # A single heading needs no subtitle band. Use only space under the
        # actual title and keep the footer and the reserved page unchanged.
        edge = max((ph.top.inches+ph.height.inches for ph in slide.placeholders
                    if ph.has_text_frame and ph.text.strip()),default=top)
        lift = max(0,min(.28,top-edge-.12))
        for pt in ((BODY_PT,15,14) if item.display.fit_body else (BODY_PT,)):
            columns = _reading_columns(parts,width,capacity+lift,pt)
            if columns:
                body_pt,top,y = pt,top-lift,y-lift
                break
    if columns is None:
        single_width = width - .34 if layout == 'timeline' else width
        single = _column_geometry(parts, single_width, capacity)
        if single:
            columns = [(.34 if layout == 'timeline' else 0, single_width, parts, single[0], single[2])]
    if (columns is None and item.display and item.display.fit_body
            and layout == 'paragraphs' and not item.display.break_after):
        # A measured one-slide group may no longer fit when each sentence
        # starts a fresh text box. Try complete copy at supported readable sizes.
        for body_pt in (BODY_PT, 15, 14):
            columns = _columns(parts, width, capacity, size=body_pt)
            if columns:
                break
            single = _column_geometry([item.text], width, capacity, size=body_pt)
            if single:
                columns = [(0, width, [item.text], single[0], single[2])]
                break
    if columns is None:
        slide_id = presentation.slides._sldIdLst[-1]
        presentation.part.drop_rel(slide_id.rId)
        presentation.slides._sldIdLst.remove(slide_id)
        return None
    if item.title:
        heading = _text(slide, item.title, .65, top, width, heading_height,
                        size=HEADING_PT, bold=True, color=FOURIER_PURPLE)
        heading.name = 'brief:heading'
        heading.text_frame.paragraphs[0].line_spacing = Pt(HEADING_PT * LINE_HEIGHT_FACTOR)
        if len(columns) == 2 and getattr(slide, '_ada_consulting',False):
            from .decision_style import row_separator
            row_separator(slide,top+heading_height,y,x=.65,width=width)
    for x, column_width, copy, heights, gap_y in columns:
        cursor = y
        for text, height in zip(copy, heights):
            if layout == 'timeline':
                # The model, independently reviewed above, owns chronology.
                # A plain editable rule marks the sequence without inventing
                # a calendar label or extracting a guessed milestone.
                from .pptx_export import _rule
                _rule(slide, .69, cursor + .04, .035, max(.12, height - .08), FOURIER_PURPLE)
            body = _text(slide, text, .65 + x, cursor, column_width, height,
                         size=body_pt, color=FOURIER_DARK)
            body.name = 'brief:body'
            for paragraph in body.text_frame.paragraphs:
                paragraph.line_spacing = Pt(body_pt * LINE_HEIGHT_FACTOR)
            cursor += height + gap_y
    _text(slide, _source_footer(item.pages), .55, presentation.slide_height.inches - .82,
          presentation.slide_width.inches - 1.1, .20, size=9, color=FOURIER_MUTED)
    slide.notes_slide.notes_text_frame.text = '\n\n'.join(value for value in (
        notes, item.title + '\n' + item.text + '\n' + _source_footer(item.pages)) if value)
    slide._ada_summary_layout = layout
    return slide
