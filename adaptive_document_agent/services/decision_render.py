"""Fourier decision pages. Charts and tables stay native and independently traceable."""
import io
import json
from decimal import Decimal
from types import SimpleNamespace

from pptx import Presentation
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

from adaptive_document_agent.models.chart import ChartPlan
from adaptive_document_agent.models.decision import Exhibit
from .decision_layout import chart_width, columns, point_offsets
from .decision_chart_labels import use_horizontal, style_horizontal, verify_orientation
from .decision_assurance import common_qualifications
from .chart_comparison_layout import align_comparison_axes
from .decision_evidence import authored_copy, checked_edition
from .decision_passages import passage_notes
from .decision_style import latest_column, row_separator, style_body, table_edges
from .fourier_brand import PRIMARY, TEXT, MUTED, SURFACE, WHITE, TECH_BLUE, DEEP_PURPLE
from .presentation_export_trace import clear_trace, record_section
from .presentation_language import primary_display_language, resolve_language
from .text_capacity import wrap_copy


def _pages(exhibit, rows):
    return sorted(set(exhibit.context_pages) | {p for m in exhibit.measures for p in rows[m.series].pages})


def _references(point, draft, rows, binding):
    pages = set(point.context_pages)
    pages.update(cell['page'] for cell in binding.get('cells', ()))
    if point.exhibit:
        pages.update(_pages(draft.exhibits[point.exhibit-1], rows))
    return sorted(pages)


def _point_sources(result, index, page, draft, rows):
    bindings = result.decision_edition.get('numeric_bindings', {})
    return [_references(point, draft, rows, bindings.get(f'{index}.{j}', {}))
            for j, point in enumerate(page.points, 1)]


def _source(pages):
    return 'PDF  ' + ', '.join(str(p) for p in pages)


def _exhibit_source(result,exhibit,rows):
    refs = _source(_pages(exhibit,rows))
    # A bare page citation is language-neutral, including in older chart
    # checkpoints without a language profile. Resolve only visible wording.
    labels = common_qualifications(exhibit,rows,False)
    if labels and _chinese(result):
        labels = common_qualifications(exhibit,rows,True)
    footer = '     ·     '.join((refs,*labels))
    if len(wrap_copy(footer,10.85,10)) > 1:
        raise ValueError('The period qualifications exceed the visible source line.')
    return footer


def _caption(series):
    return f'{series.unit}     {series.periods[-1]} vs {series.periods[-2]}'


def _matrix(exhibit, rows, chinese):
    if exhibit.layout in ('balances','annual_and_balances'):
        from .decision_balances import balance_grid
        return balance_grid(exhibit,rows,chinese)
    periods = rows[exhibit.measures[0].series].periods
    if exhibit.layout=='statement':
        from .decision_statements import statement
        view = statement(exhibit,rows)
        table = [['指标' if chinese else 'Measure','单位' if chinese else 'Unit',*view['periods']]]
        for item in view['rows']:
            table.append([item['label'],item['unit'],*item['values']])
            comparison = view.get('rate_comparison')
            if comparison and item.get('series')==comparison['source_rate']:
                table[-1][1] = '披露值 %' if chinese else 'Reported %'
                table.append(['按披露金额复算' if chinese else 'Recalculated from amounts',
                              '%', *comparison['calculated']])
        return table
    if exhibit.layout=='matrix':
        from .decision_review import matrix_groups
        groups = matrix_groups(exhibit,rows)
        first = next(iter(groups.values()))
        header = ['类别' if chinese else 'Category']
        header.extend(f'{name}\n{period}\n{series.unit}' for name,series in first.items() for period in periods)
        return [header,*[[name,*[o.raw_value for series in group.values() for o in series.observations]]
                         for name,group in groups.items()]]
    if exhibit.layout == 'chart_table':
        extra = exhibit.measures[1:]
        header = ['期间' if chinese else 'Period', *[m.label+'\n'+rows[m.series].unit for m in extra]]
        return [header, *[[p, *[rows[m.series].observations[i].raw_value for m in extra]]
                          for i,p in enumerate(periods)]]
    table = [['指标' if chinese else 'Measure', '单位' if chinese else 'Unit', *periods]]
    for m in exhibit.measures:
        s = rows[m.series]
        table.append([m.label, s.unit, *[o.raw_value for o in s.observations]])
    return table


def _chinese(result):
    return primary_display_language(resolve_language(result.profile).language) == 'chinese'


def reviewed_display(result):
    """Only exact reviewer-approved copy, native labels and deterministic projections."""
    draft, rows = checked_edition(result)
    yield from authored_copy(draft)
    for x in draft.exhibits:
        yield _exhibit_source(result,x,rows)
        for m in x.chart_measures:
            s = rows[m.series]
            yield _caption(s)
            yield s.change
            yield from s.periods
        if x.layout != 'charts':
            for row in _matrix(x, rows, _chinese(result)):
                yield from row
    for i, section in enumerate(draft.pages, 1):
        if not isinstance(section, Exhibit):
            yield _source(sorted(set().union(*_point_sources(result, i, section, draft, rows))))


def _put(slide, role, text, x, y, w, h, size, *, color=TEXT, bold=False, align='left'):
    from .pptx_export import _text
    shape = _text(slide, text, x, y, w, h, size=size, color=color, bold=bold, align=align)
    shape.name = 'composed:' + role
    return shape


def _footer(slide, pages):
    _put(slide, 'source', _source(pages), .47, 6.30, 10.85, .20, 10, color=MUTED)


def _base(deck, key, page):
    from .pptx_export import _base_slide, _content_zone
    slide = _base_slide(deck, page.title, page.takeaway, measured_copy=True)
    style_body(slide)
    slide.name = 'composed_decision_' + key
    top, height = _content_zone(slide)
    return slide, top + .06, height - .06


def _charts(slide, exhibit, rows, top, bottom):
    from .pptx_export import _add_native_chart
    panels = []
    measures = exhibit.chart_measures
    width = chart_width(exhibit)
    heading_height = max(len(wrap_copy(m.label, width-.12, 16)) for m in measures) * .29 + .06
    y = top + heading_height
    narrow = width < 4.5
    for pos, m in enumerate(measures):
        x = .47 + (width+.32)*pos
        series = rows[m.series]
        _put(slide, f'label-{pos}', m.label, x, top, width, heading_height, 16,
             bold=True, color=DEEP_PURPLE)
        _put(slide, f'unit-{pos}', _caption(series), x, y, width if narrow else width-1.64, .38,
             10 if narrow else 10.5, color=MUTED)
        _put(slide, f'change-{pos}', series.change, x if narrow else x+width-1.60,
             y+.36 if narrow else y, width if narrow else 1.60, .33,
             15, bold=True, color=PRIMARY, align='left' if narrow else 'right')
        values = list(series.observations)
        mark = "horizontal_bar" if use_horizontal(m,series,width) else m.mark
        chart = ChartPlan(id=f'decision_series_{m.series}', title=m.label, chart_type=mark,
                          question=exhibit.title, observation_ids=[o.id for o in values],
                          source_pages=series.pages)
        chart_y = y + (.71 if narrow else .40)
        rect = (x, chart_y, width, bottom-chart_y)
        if rect[3] < 1.45:
            raise ValueError('Insufficient chart height for ' + exhibit.title)
        scale, unit = _add_native_chart(slide, chart, values, rect, compact=True, source_window=True)
        shape = slide.shapes[-1]
        shape.name = 'chart:' + chart.id
        if m.mark == 'bar':
            latest_column(shape.chart)
        panels.append((shape.chart, values, scale, unit, rect))
    align_comparison_axes(panels)
    for m,(chart,_,_,_,rect) in zip(measures,panels,strict=True):
        if use_horizontal(m,rows[m.series],width):
            style_horizontal(chart,rect)


def _table(slide, exhibit, rows, top, bottom, chinese):
    from .pptx_export import _cell_style
    from .decision_layout import paired_row_style
    body_pt, inset, padding = paired_row_style(exhibit)
    values = _matrix(exhibit, rows, chinese)
    mixed = exhibit.layout == 'chart_table'
    width = chart_width(exhibit) if mixed else 11.60
    x = .47 + width + .32 if mixed else .47
    grouped = exhibit.layout=='matrix'
    first = [1.75] if grouped else [1.13] if mixed else [3.25, 1.55]
    header_rows = {0}
    if exhibit.layout=='annual_and_balances':
        from .decision_balances import split_rows
        annual,_ = split_rows(exhibit,rows)
        header_rows.add(len(annual)+1)
    if exhibit.layout in ('statement','balances','annual_and_balances','paired_table'):
        first = [3.88,1.74]
    count = len(values[0]) - len(first)
    widths = first + [(width-sum(first))/count] * count
    if exhibit.layout in ('balances','annual_and_balances'):
        # Give qualified dates room without shrinking the table font.
        widths = first + [2.18,2.18,width-sum(first)-4.36]
    shape = slide.shapes.add_table(len(values), len(widths), Inches(x), Inches(top),
                                   Inches(width), Inches(bottom-top))
    shape.name = 'table:decision'
    table = shape.table
    for j,w in enumerate(widths):
        table.columns[j].width = Inches(w)
    needed = []
    spec = exhibit.reconciliation
    emphasized = ({m.label for m in exhibit.measures if m.series in (spec.reported,spec.adjusted)}
                  if spec else set())
    for i, row in enumerate(values):
        heights = []
        header = i in header_rows
        for j, text in enumerate(row):
            cell = table.cell(i,j)
            cell.text = text
            is_unit = not mixed and not grouped and j == 1
            pt = 11 if is_unit or (header and (grouped or mixed or j>=2)) or (mixed and j==0) else body_pt
            lines = sum(len(wrap_copy(line,widths[j]-.14,pt)) for line in text.splitlines())
            heights.append(lines * pt/72 * 1.20 + padding)
            # In a horizontal time series the last column is the closing
            # period or its change. In a chart companion, periods run down.
            # A matrix has several measures and no single last comparison.
            focus = not header and not grouped and (
                i == len(values)-1 if mixed else j == len(row)-1)
            subtotal = not header and row[0] in emphasized
            fill = DEEP_PURPLE if header else SURFACE if subtotal or focus else WHITE
            ink = WHITE if header else MUTED if is_unit else DEEP_PURPLE if subtotal or focus else TEXT
            _cell_style(cell, fill=fill, color=ink, size=pt,
                        bold=header or j == 0 or focus or (not is_unit and subtotal))
            table_edges(cell, header=header, subtotal=subtotal, final_row=i == len(values)-1)
            if exhibit.layout in ('annual_and_balances','statement','paired_table'):
                # Keep both insets inside the measured row allowance above.
                # A viewer can grow a row past the stored shape bounds otherwise.
                cell.margin_top = cell.margin_bottom = Inches(inset)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            for paragraph in cell.text_frame.paragraphs:
                paragraph.alignment = PP_ALIGN.LEFT if j < len(first) else PP_ALIGN.RIGHT
        needed.append(max(heights))
    free = bottom - top - sum(needed)
    if free < -.01:
        raise ValueError(f'Insufficient space for the table on {exhibit.title!r}.')
    header_extra = min(.14, free/len(needed))
    body_extra = (free - len(header_rows)*header_extra) / (len(needed)-len(header_rows))
    for i, (row, height) in enumerate(zip(table.rows, needed, strict=True)):
        row.height = Inches(height + (header_extra if i in header_rows else body_extra))


def _scope(key, title, pages, observations=(), charts=()):
    return SimpleNamespace(id=key, title=title, section_title=title, slide_type='analysis',
                           theme_id=key, source_pages=pages, visual_blocks=[], chart_ids=list(charts),
                           observation_ids=[o.id for o in observations])


def _exhibit_frame(deck, n, exhibit):
    slide, top, height = _base(deck, str(n), exhibit)
    copy_h = max(.62, .295 * len(wrap_copy(exhibit.implication, 11.28, 16)) + .07)
    return slide, top, top + height - copy_h - .13, copy_h


def _exhibit(deck, result, n, exhibit, rows):
    pages = _pages(exhibit, rows)
    selected = [rows[m.series] for m in exhibit.measures]
    observations = [o for s in selected for o in s.observations]
    if exhibit.reconciliation:
        singletons = {o.id:o for s in selected for o in s.singletons}
        observations.extend(singletons[item.observation] for item in exhibit.reconciliation.additional)
    scope = _scope(f'decision_exhibit_{n}', exhibit.title, pages,
                   observations,
                   [f'decision_series_{m.series}' for m in exhibit.chart_measures])
    with record_section(deck, scope, result):
        slide, top, bottom, copy_h = _exhibit_frame(deck, n, exhibit)
        if exhibit.chart_measures:
            _charts(slide, exhibit, rows, top, bottom)
        if exhibit.layout != 'charts':
            _table(slide, exhibit, rows, top, bottom, _chinese(result))
        row_separator(slide, bottom, bottom+.11)
        _put(slide, 'implication', exhibit.implication, .47, bottom+.11, 11.6, copy_h, 16,
             color=DEEP_PURPLE)
        _put(slide,'source',_exhibit_source(result,exhibit,rows),
             .47,6.30,10.85,.20,10,color=MUTED)
        slide.notes_slide.notes_text_frame.text = 'Sources\n' + '\n'.join(
            json.dumps(s.record(), ensure_ascii=False) for s in selected)
        if exhibit.layout=='statement':
            from .decision_statements import statement
            slide.notes_slide.notes_text_frame.text += '\n'+json.dumps(statement(exhibit,rows),ensure_ascii=False)
        return slide


def _narrative(deck, result, n, page, draft, rows, links):
    references = _point_sources(result, n, page, draft, rows)
    pages = sorted(set().union(*references))
    previous = result.decision_edition.get('continuation_offsets', {}).get(str(n), 0)
    with record_section(deck, _scope('decision_text_' + str(n), page.title, pages), result):
        slide, top, height = _base(deck, 'text_' + str(n), page)
        style = columns(page, height)
        last_bottom = None
        for i, (point, (offset, space)) in enumerate(zip(page.points, point_offsets(page,height), strict=True)):
            y = top + offset
            if last_bottom is not None:
                row_separator(slide, last_bottom, y)
            last_bottom = y + space
            _put(slide, f'ordinal-{i}', f'{previous+i+1:02}', .47, y,
                 style.heading_x-.62, .52, style.ordinal, color=PRIMARY, bold=True)
            label = _put(slide, f'heading-{i}', point.heading, style.heading_x, y+.02,
                         style.heading_width, space-.02, style.heading_pt, bold=True, color=DEEP_PURPLE)
            if point.exhibit:
                links.append((label, point.exhibit))
            _put(slide, f'point-{i}', point.text, style.body_x, y+.02,
                 style.body_width, space-.02, style.body_pt)
        _footer(slide, pages)
        slide.notes_slide.notes_text_frame.text = 'Sources\n' + '\n'.join(
            f'{p.heading}  PDF ' + ', '.join(map(str, refs))
            for p, refs in zip(page.points, references, strict=True))
        if notes := passage_notes(result.decision_edition,n):
            slide.notes_slide.notes_text_frame.text += '\n' + '\n'.join(notes)


def render(deck, result):
    from .pptx_export import _add_company_at_a_glance, _add_cover
    from .presentation_style import deck_color_map
    draft, rows = checked_edition(result)
    clear_trace(result)
    layout = {s.slide_type:s for s in result.presentation_plan.slides}
    _add_cover(deck, result, title=layout['cover'].title, purpose=draft.subject)
    groups = [[m.label for m in x.chart_measures] for x in draft.exhibits if x.chart_measures]
    deck._ada_colors = deck_color_map([k for group in groups for k in group], groups=groups,
        preferred={k:(PRIMARY, TECH_BLUE, DEEP_PURPLE)[i] for group in groups for i,k in enumerate(group)})
    links, targets = [], []
    for offset in range(len(draft.pages)+1):
        if offset == draft.introduction_after:
            with record_section(deck, layout['company_overview'], result):
                start = len(deck.slides)
                _add_company_at_a_glance(deck, result, layout['company_overview'])
                for index in range(start, len(deck.slides)):
                    style_body(deck.slides[index], introduction=True)
        if offset == len(draft.pages):
            break
        page = draft.pages[offset]
        if isinstance(page, Exhibit):
            targets.append(_exhibit(deck, result, len(targets)+1, page, rows))
        else:
            _narrative(deck, result, offset+1, page, draft, rows, links)
    for shape, number in links:
        shape.click_action.target_slide = targets[number-1]


def verified_table(table, exhibit, rows, chinese):
    """Both review and final export must read the same complete, ordered cells."""
    actual = [[cell.text for cell in row.cells] for row in table.rows]
    if actual != _matrix(exhibit, rows, chinese):
        raise ValueError('A native comparison table differs from the source.')
    return actual


def verified_charts(slide, exhibit, rows):
    """Read each chart with its own visible captions before review and on export."""
    from .display_copy_tokens import language_copy_key

    charts = [shape for shape in slide.shapes if shape.has_chart]
    if len(charts) != len(exhibit.chart_measures):
        raise ValueError('Incorrect number of native charts.')
    captions = {}
    for shape in slide.shapes:
        if shape.name.startswith(('composed:label-', 'composed:unit-', 'composed:change-')):
            if shape.name in captions or not shape.has_text_frame:
                raise ValueError('Duplicate or invalid native chart caption.')
            captions[shape.name] = shape

    verified = []
    for pos, (measure, shape) in enumerate(zip(exhibit.chart_measures, charts, strict=True)):
        series = rows[measure.series]
        chart = shape.chart
        verify_orientation(chart,measure,series,shape.width.inches,shape.height.inches)
        if (shape.name != f'chart:decision_series_{measure.series}' or len(chart.series) != 1
                or chart.series[0].name != measure.label
                or tuple(c.label for c in chart.plots[0].categories) != series.periods
                or tuple(Decimal(str(v)) if v is not None else None
                         for v in chart.series[0].values) != series.values):
            raise ValueError('Native chart series, periods or values changed for ' + measure.label)
        copy = {}
        for role, expected in [('label', measure.label), ('unit', _caption(series)), ('change', series.change)]:
            box = captions.pop(f'composed:{role}-{pos}', None)
            if (box is None or language_copy_key(box.text) != language_copy_key(expected)
                    or box.left < shape.left - 1 or box.left + box.width > shape.left + shape.width + 1):
                raise ValueError(f'Native chart {role} missing, moved or changed for {measure.label}')
            copy[role] = box.text
        verified.append(copy)
    if captions:
        raise ValueError('Unmatched native chart caption.')
    return verified


def verify_saved(payload, result):
    """Reopen OOXML and verify sequence, exact wording, native exhibits and links."""
    from .summary_export import verify_summary_export
    from .slide_budgets import require_exported_budgets
    from .compact_evidence import check_archive
    from .display_copy_tokens import language_copy_key

    check_archive(payload, result)
    draft, rows = checked_edition(result)
    deck = Presentation(io.BytesIO(payload))
    verify_summary_export(deck, result)
    require_exported_budgets(deck, result)
    intro_count = verify_physical_layout(deck,result,draft)
    prefix = 'composed_decision_'
    ordered = [(i,s) for i,s in enumerate(deck.slides) if s.name.startswith(prefix)]
    if len(ordered) != len(draft.pages):
        raise ValueError('An approved decision page is missing or duplicated.')
    targets = [s for (_,s), page in zip(ordered, draft.pages, strict=True) if isinstance(page, Exhibit)]
    exhibit_id = 0
    for index, ((position, slide), page) in enumerate(zip(ordered, draft.pages, strict=True), 1):
        if position != index + (intro_count if index > draft.introduction_after else 0):
            raise ValueError('The approved introduction order changed.')
        shapes = {s.name:s for s in slide.shapes}
        visible = {language_copy_key(s.text) for s in slide.shapes if s.has_text_frame}
        if not all(language_copy_key(t) in visible for t in (page.title, page.takeaway)):
            raise ValueError(f'An approved headline changed on page {position+1}.')
        if not isinstance(page, Exhibit):
            if slide.name != prefix+'text_'+str(index):
                raise ValueError('The narrative order changed.')
            previous = result.decision_edition.get('continuation_offsets', {}).get(str(index), 0)
            if any(note not in slide.notes_slide.notes_text_frame.text
                   for note in passage_notes(result.decision_edition,index)):
                raise ValueError('An exported paragraph source changed.')
            for i,point in enumerate(page.points):
                if shapes[f'composed:ordinal-{i}'].text != f'{previous+i+1:02}':
                    raise ValueError('A narrative continuation lost its point order.')
                if any(language_copy_key(t) not in visible for t in (point.heading, point.text)):
                    raise ValueError('An approved decision point changed.')
                target = shapes[f'composed:heading-{i}'].click_action.target_slide
                if ((not point.exhibit and target is not None) or
                        (point.exhibit and (not target or target.slide_id != targets[point.exhibit-1].slide_id))):
                    raise ValueError('A decision link points to the wrong exhibit.')
            continue
        exhibit_id += 1
        audited = result.decision_edition.get('audit',{}).get('exhibits',{}).get(str(exhibit_id))
        if audited and (audited['slide']!=position+1 or audited['authored']!=index or
                        audited['series']!=[m.series for m in page.measures]):
            raise ValueError('The saved exhibit position differs from its evidence audit.')
        if slide.name != prefix+str(exhibit_id) or language_copy_key(page.implication) not in visible:
            raise ValueError('The approved exhibit sequence or interpretation changed.')
        if language_copy_key(_exhibit_source(result,page,rows)) not in visible:
            raise ValueError('The cited source or its period qualification changed.')
        verified_charts(slide, page, rows)
        tables = [sh.table for sh in slide.shapes if sh.has_table]
        if len(tables) != int(page.layout != 'charts'):
            raise ValueError('Incorrect number of native tables.')
        if tables:
            verified_table(tables[0],page,rows,_chinese(result))


def verify_physical_layout(deck,result,draft):
    """Confirm item-by-item pagination and totals on the reopened file."""
    from .summary_pagination import introduction_pages, item_locations
    expected = introduction_pages(result)
    positions = item_locations(deck)
    first = 2+draft.introduction_after
    if positions!={first+i:list(group) for i,group in enumerate(expected)}:
        raise ValueError('The exported introduction changed its physical item positions.')
    count = len(positions)
    total = len(deck.slides)
    record = result.decision_edition
    audit = record.get('audit',{}).get('counts')
    if (total!=len(draft.pages)+count+2 or count!=record['page_budget']['reserved_introduction']
            or total>min(20,record['total_limit'])
            or (audit and (total!=audit['total'] or count!=audit['introduction']))):
        raise ValueError('Saved page counts differ from the verified physical plan.')
    return count
