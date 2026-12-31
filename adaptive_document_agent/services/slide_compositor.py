"""Evidence-driven slide composition, independent of issuer, industry and document type.

The planner owns meaning and evidence selection. This module owns geometry only:
roles determine slots, content determines capacity, and overflow is continued,
never clipped or replaced with invented filler.
"""

from dataclasses import dataclass
import json
import re

from adaptive_document_agent.document_model import display_metric_name
from adaptive_document_agent.models import ChartPlan, PipelineResult, PresentationSlide

from .presentation_style import CHART_TITLE_PT, DARK, FONT, FOOTNOTE_PT, GUTTER, MUTED, PURPLE
from .presentation_labels import qualified_metric_name, qualify_heading, readable_chart_heading

COMMENTARY_PT = 16
COMMENTARY_LINE_PT = 20


class _ChartCapacityError(ValueError):
    """Readable chart geometry needs fewer panels on the physical page."""

    def __init__(self, message, chart_id=None):
        super().__init__(message)
        self.chart_id = chart_id


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    w: float
    h: float

    def tuple(self):
        return self.x, self.y, self.w, self.h


@dataclass(frozen=True)
class CompositionGeometry:
    charts: list[Rect]
    support: Rect | None
    commentary: Rect | None
    footer: Rect


def compose_geometry(width: float, height: float, top: float, chart_count: int, *,
                     layout: str, has_support: bool, has_commentary: bool,
                     commentary_text: str = "", bottom_reserve: float = 0,
                     chart_min_widths: list[float] | None = None,
                     prefer_side_commentary: bool = False,
                     support_sidebar: bool = False) -> CompositionGeometry:
    """Partition the content zone into non-overlapping slots with a common baseline."""
    left, total = 0.55, width - 1.1
    # Reserve the template's copyright/page-number band separately from sources.
    bottom = height - 1.02 - bottom_reserve
    footer = Rect(left, height - 0.82, total, 0.20)
    support = commentary = None
    chart_bottom = bottom
    def row_rects():
        available = total - GUTTER * (chart_count - 1)
        minimums = chart_min_widths or [2.4] * chart_count
        if len(minimums) != chart_count or sum(minimums) > available + 1e-6:
            raise _ChartCapacityError('Chart labels need more horizontal space; paginate the charts.')
        spare = (available - sum(minimums)) / chart_count
        x, rectangles = left, []
        for minimum in minimums:
            rectangles.append(Rect(x, top, minimum + spare, chart_bottom - top))
            x += minimum + spare + GUTTER
        return rectangles
    if chart_count == 0:
        if has_support and layout == "kpi_band":
            support = Rect(left, top, total, 1.02)
            commentary = Rect(left, top + 1.02 + GUTTER, total, bottom - top - 1.02 - GUTTER) if has_commentary else None
        elif has_support and has_commentary:
            support = Rect(left, top, total * .40, bottom - top)
            commentary = Rect(left + total * .40 + GUTTER, top, total * .60 - GUTTER, bottom - top)
        elif has_support:
            support = Rect(left, top, total, bottom - top)
        elif has_commentary:
            commentary = Rect(left, top, total, bottom - top)
        return CompositionGeometry([], support, commentary, footer)
    if support_sidebar and chart_count == 2 and has_support:
        # A complete small table can use vertical space beside a chart pair
        # instead of forcing both plots above a fixed-height support band.
        side_w = max(3.0, total * .28)
        chart_w = total - side_w - GUTTER
        minimums = chart_min_widths or [2.4, 2.4]
        spare = chart_w - GUTTER - sum(minimums)
        if len(minimums) != 2 or spare < -1e-6:
            raise _ChartCapacityError('The chart pair cannot fit beside its support table.')
        widths = [w + spare / 2 for w in minimums]
        charts = [Rect(left, top, widths[0], bottom - top),
                  Rect(left + widths[0] + GUTTER, top, widths[1], bottom - top)]
        right = left + chart_w + GUTTER
        support_h = (bottom - top) * .55 if has_commentary else bottom - top
        support = Rect(right, top, side_w, support_h)
        if has_commentary:
            commentary = Rect(right, top + support_h + GUTTER, side_w,
                              bottom - top - support_h - GUTTER)
        return CompositionGeometry(charts, support, commentary, footer)
    if layout == "kpi_band" and has_support:
        support = Rect(left, top, total, 1.02)
        top += 1.02 + GUTTER
        if has_commentary:
            needed = len(_lines(commentary_text, total - .18, COMMENTARY_PT)) * COMMENTARY_LINE_PT / 72 + .21
            band_h = max(.45, min(needed, bottom - top - GUTTER - 1.8))
            commentary = Rect(left, bottom - band_h, total, band_h)
            chart_bottom = commentary.y - GUTTER
        charts = row_rects()
        if any(r.h < 1.8 - 1e-6 or r.w < 2.4 for r in charts):
            # Preserve content with the established overflow/continuation path.
            return compose_geometry(width, height, support.y, chart_count,
                layout="two_up", has_support=has_support, has_commentary=has_commentary,
                commentary_text=commentary_text, bottom_reserve=bottom_reserve, chart_min_widths=chart_min_widths,
                prefer_side_commentary=prefer_side_commentary)
        return CompositionGeometry(charts, support, commentary, footer)
    # A short caption should not consume an otherwise empty side column.
    # Keep longer prose beside the chart; a measured bottom band gives a short
    # caption its complete copy while returning horizontal space to the plot.
    short_caption = (not prefer_side_commentary and has_commentary and bool(commentary_text.strip())
                     and len(_lines(commentary_text, total - .18, COMMENTARY_PT)) <= 2)
    side = chart_count == 1 and (has_support or (has_commentary and not short_caption))
    if side:
        cw = (total - GUTTER) * 0.64
        charts = [Rect(left, top, cw, bottom - top)]
        right = left + cw + GUTTER
        rw = total - cw - GUTTER
        if has_support and has_commentary:
            support = Rect(right, top, rw, (bottom - top) * 0.55)
            commentary = Rect(right, support.y + support.h + GUTTER, rw, bottom - support.y - support.h - GUTTER)
        elif has_support:
            support = Rect(right, top, rw, bottom - top)
        else:
            commentary = Rect(right, top, rw, bottom - top)
    else:
        if has_support or has_commentary:
            band_h = 1.22 if has_support else .45
            if has_commentary:
                text_width = total * .52 - GUTTER if has_support else total
                needed = len(_lines(commentary_text, text_width - .18, COMMENTARY_PT)) * COMMENTARY_LINE_PT / 72 + .23
                band_h = max(band_h, min(needed, bottom - top - GUTTER - 2.2))
            chart_bottom = bottom - band_h - GUTTER
            if has_support and has_commentary:
                support = Rect(left, bottom - band_h, total * 0.48, band_h)
                commentary = Rect(left + total * 0.48 + GUTTER, bottom - band_h, total * 0.52 - GUTTER, band_h)
            elif has_support:
                support = Rect(left, bottom - band_h, total, band_h)
            else:
                commentary = Rect(left, bottom - band_h, total, band_h)
        if chart_count == 2 and layout == "hero_plus_supporting":
            hero_w = (total - GUTTER) * 0.62
            charts = [Rect(left, top, hero_w, chart_bottom - top),
                      Rect(left + hero_w + GUTTER, top, total - hero_w - GUTTER, chart_bottom - top)]
        elif chart_count == 3 and layout == "hero_plus_supporting":
            hero_w = (total - GUTTER) * 0.62
            rh = (chart_bottom - top - GUTTER) / 2
            charts = [Rect(left, top, hero_w, chart_bottom - top),
                      Rect(left + hero_w + GUTTER, top, total - hero_w - GUTTER, rh),
                      Rect(left + hero_w + GUTTER, top + rh + GUTTER, total - hero_w - GUTTER, rh)]
        else:
            charts = row_rects()
    if any(r.h < 1.4 or r.w < 2.4 for r in charts):
        raise _ChartCapacityError("Slide composition cannot fit readable charts; split the evidence into additional pages.")
    return CompositionGeometry(charts, support, commentary, footer)


def _lines(text: str, width: float, size: float) -> list[str]:
    from .text_capacity import wrap_copy
    return wrap_copy(text, width, size)


def _period_table_layout(cells: list[list[str]], width: float, label_fraction: float):
    """Fit complete period columns by measured copy, before creating overflow.

    A fixed label fraction can add a whole line to a metric even while adjacent
    period columns have spare width. Search the bounded column allocations at
    the same readable font size; never shorten a label, period or value.
    """
    columns = len(cells[0]) - 1
    candidates = []
    for fraction in {label_fraction, *(step / 100 for step in range(20, 71))}:
        widths = [width * fraction] + [width * (1 - fraction) / columns] * columns
        wrapped = [["\n".join(_lines(value, cell_width - .30, 14))
                    for value, cell_width in zip(row, widths)] for row in cells]
        heights = [max(.4, max(len(value.splitlines()) for value in row) * .24 + .14)
                   for row in wrapped]
        # When total heights tie, preserve intact period headings, then prefer
        # the established proportions to avoid gratuitous layout changes.
        score = (round(sum(heights), 6), sum(len(value.splitlines()) for value in wrapped[0][1:]),
                 abs(fraction - label_fraction), fraction)
        candidates.append((score, widths, wrapped, heights))
    _, widths, wrapped, heights = min(candidates, key=lambda candidate: candidate[0])
    return widths, wrapped, heights


def _put_text(slide, text: str, rect: Rect, *, size=12, bold=False, color=DARK):
    from .pptx_export import _text
    shape = _text(slide, text, *rect.tuple(), size=size, bold=bold, color=color)
    shape.name = f"composed:text:{shape.shape_id}"
    return shape


def _put_commentary(slide, text: str, rect: Rect, *, size=COMMENTARY_PT, leading=COMMENTARY_LINE_PT) -> str:
    # Partition the original string, preserving paragraphs and even long IDs.
    # Inserted line breaks would split phrases; joining wrapped words would
    # erase paragraph boundaries and could corrupt identifiers at a page break.
    lines = _lines(text, rect.w - .18, size)
    # On a full continuation, a half point of line spacing can keep the last
    # qualification with its source. Never shrink the type or compact a page
    # that would still overflow.
    if (slide.name == 'composed_continuation' and leading - .5 >= size * 1.17
            and len(lines) * leading > (rect.h - .10) * 72
            and len(lines) * (leading - .5) <= (rect.h - .12) * 72):
        leading -= .5
    capacity = max(1, int((rect.h - .10) * 72 / leading))
    from .pptx_export import _rule
    cut = sum(len(line) for line in lines[:capacity])
    if cut < len(text):
        # Prefer a complete paragraph/sentence over fragments such as a currency
        # prefix separated from its amount. Oversized single sentences still
        # make progress and retain every character on the following page.
        boundaries = [m.end() for m in re.finditer(r"\n+|(?<=[.!?。！？])\s+", text[:cut])]
        if boundaries:
            cut = boundaries[-1]
    _rule(slide, rect.x, rect.y + .03, .035, min(rect.h - .06, .62), PURPLE)
    body = _put_text(slide, text[:cut],
                     Rect(rect.x + .18, rect.y, rect.w - .18, rect.h), size=size)
    from pptx.util import Pt
    for paragraph in body.text_frame.paragraphs:
        paragraph.line_spacing = Pt(leading)
    # A sentence-boundary cut can leave most of the allocated sidebar empty.
    # Retain exactly the same copy, wrapping and font while exposing that real
    # whitespace to the subsequent lossless continuation-packing pass.
    from pptx.util import Inches
    used_height = len(_lines(text[:cut], rect.w - .18, size)) * leading / 72 + .12
    body.height = Inches(min(rect.h, used_height))
    # Reflow on the next page, whose text column can be wider than this slot.
    return text[cut:]


def _base(presentation, title, message):
    from .pptx_export import _base_slide, _content_zone, _style_content_header
    slide = _base_slide(presentation, title, message)
    # Reflow the complete planned copy, retaining the template's header roles.
    _style_content_header(slide, title, message)
    return slide, _content_zone(slide)[0]


def _split_header_subtitle(subtitle: str) -> tuple[str, str]:
    """Keep complete sentences in the header and move excess copy to commentary."""
    if len(subtitle) <= 175 and len(_lines(subtitle, 8.91, 18)) <= 3:
        return subtitle, ""
    boundaries = (match.end() for match in re.finditer(r"(?<=[.!?。！？])\s+|\n+", subtitle))
    fitting = [end for end in boundaries
               if len(subtitle[:end].rstrip()) <= 175
               and len(_lines(subtitle[:end].rstrip(), 8.91, 18)) <= 3]
    if not fitting:
        return "", subtitle.strip()
    split = fitting[-1]
    return subtitle[:split].rstrip(), subtitle[split:].strip()


def render_composed_slide(presentation, slide_plan: PresentationSlide, charts: list[ChartPlan],
                          result: PipelineResult, index, *, preserve_charts=False) -> list:
    """Paginate capacity failures without changing the planned evidence contract."""
    start = len(presentation.slides)
    try:
        rendered = _render_composed_slide(presentation, slide_plan, charts, result, index,
                                          preserve_charts=preserve_charts)
    except _ChartCapacityError as exc:
        # Roll back only pages created by this attempt, including any charts
        # already drawn before a later panel failed. Never leave partial pages.
        for slide_id in list(presentation.slides._sldIdLst)[start:]:
            presentation.part.drop_rel(slide_id.rId)
            presentation.slides._sldIdLst.remove(slide_id)
        if len(charts) <= 1:
            if not charts:
                raise
            # A wide legend can still fail after header reflow. Finally give
            # the chart the whole content zone and continue the complete
            # support/copy, retaining source qualifications on the chart page.
            for full_width_chart in (False, True):
                try:
                    return _render_composed_slide(presentation, slide_plan, charts, result, index,
                        preserve_charts=preserve_charts, compact_header=True,
                        full_width_chart=full_width_chart)
                except Exception as retry_error:
                    for slide_id in list(presentation.slides._sldIdLst)[start:]:
                        presentation.part.drop_rel(slide_id.rId)
                        presentation.slides._sldIdLst.remove(slide_id)
                    if not isinstance(retry_error, _ChartCapacityError) or full_width_chart:
                        raise
        if (len(charts) == 2 and any(b.role == 'table' for b in slide_plan.visual_blocks)
                and not any(b.role == 'kpi' for b in slide_plan.visual_blocks)):
            from .qa_reporter import CriticalQAError
            try:
                candidate = _render_composed_slide(presentation, slide_plan, charts, result, index,
                    preserve_charts=preserve_charts, support_sidebar=True)
                validate_composed_geometry(presentation)
                if len(candidate) == 1:
                    return candidate
            except (_ChartCapacityError, CriticalQAError):
                pass
            # Reject an overflowing candidate as a unit. The ordinary split
            # below must never inherit its partial charts or table fragments.
            for slide_id in list(presentation.slides._sldIdLst)[start:]:
                presentation.part.drop_rel(slide_id.rId)
                presentation.slides._sldIdLst.remove(slide_id)
        ordered_ids = list(dict.fromkeys(
            [cid for b in slide_plan.visual_blocks if b.role == "hero" for cid in b.chart_ids]
            + [c.id for c in charts]))
        lookup = {c.id: c for c in charts}
        ordered = [lookup[cid] for cid in ordered_ids if cid in lookup]
        if len(ordered) <= 1:
            raise
        split = max(1, (len(ordered) + 1) // 2)
        if exc.chart_id in ordered_ids:
            # Isolate a space-hungry leading chart instead of repeatedly
            # forcing it into the same undersized row. Keep evidence order.
            position = [c.id for c in ordered].index(exc.chart_id)
            split = max(1, position)
        rendered = _paginate_chart_slide(presentation, slide_plan,
                                        (ordered[:split], ordered[split:]), result, index)
    from .composition_pagination import compact_support_pages
    rendered = compact_support_pages(presentation, slide_plan, charts, result, index, rendered)
    from .composition_commentary_packing import pack_commentary_pages
    rendered = pack_commentary_pages(presentation, rendered, charts, index)
    from .chart_commentary_layout import fit_bounded_chart_copy
    return fit_bounded_chart_copy(presentation, rendered, slide_plan, charts, result, index, preserve_charts)


def _paginate_chart_slide(presentation, slide_plan: PresentationSlide,
                          groups: tuple[list[ChartPlan], list[ChartPlan]],
                          result: PipelineResult, index) -> list:
    """Keep support/commentary once and retain every selected chart in order."""
    rendered = []
    plotted = {oid for group in groups for chart in group for oid in chart.observation_ids}
    blocks_to_keep = [block for block in slide_plan.visual_blocks if not (
        slide_plan.layout != 'kpi_band' and block.role in {'kpi', 'table'}
        and block.observation_ids and set(block.observation_ids) <= plotted)]
    if (slide_plan.layout != 'kpi_band'
            and not any(b.role == 'kpi' for b in slide_plan.visual_blocks)):
        from .composition_pagination import unplotted_table_ids
        blocks_to_keep = [b.model_copy(update={'observation_ids': unplotted_table_ids(b.observation_ids, plotted, index)})
                          if b.role == 'table' else b for b in blocks_to_keep]
    retained_insights = list(dict.fromkeys([*slide_plan.insight_ids,
        *(iid for block in slide_plan.visual_blocks for iid in block.insight_ids)]))
    for part, group in enumerate(groups):
        from .presentation_section_titles import section_heading
        continuation_heading = section_heading(result, slide_plan) or slide_plan.title
        if len(_lines(continuation_heading, 8.91, 32)) > 2:
            continuation_heading = ' and '.join(dict.fromkeys(readable_chart_heading(c.title) for c in group))
        cids = {c.id for c in group}
        blocks = [b.model_copy(update={"chart_ids": [cid for cid in b.chart_ids if cid in cids],
                                      'insight_ids': [] if part else b.insight_ids})
                  for b in blocks_to_keep
                  if any(cid in cids for cid in b.chart_ids) or (not part and not b.chart_ids)]
        physical = slide_plan.model_copy(update={
            "chart_ids": [c.id for c in group], "visual_blocks": blocks,
            "title": continuation_heading + ' (continued)' if part else slide_plan.title,
            'message': '' if part else slide_plan.message,
            "bullets": [] if part else slide_plan.bullets,
            "bullet_observation_ids": [] if part else slide_plan.bullet_observation_ids,
            "insight_ids": [] if part else retained_insights,
            "observation_ids": [] if part else slide_plan.observation_ids,
            "layout": "two_up" if len(group) > 1 else 'single' if part else "chart_plus_commentary"})
        rendered.extend(render_composed_slide(presentation, physical, group, result, index, preserve_charts=True))
    from .composition_commentary_packing import pack_commentary_pages
    return pack_commentary_pages(presentation, rendered, [c for group in groups for c in group], index)


def _render_composed_slide(presentation, slide_plan: PresentationSlide, charts: list[ChartPlan],
                           result: PipelineResult, index, *, preserve_charts=False,
                           compact_header=False, support_sidebar=False, full_width_chart=False,
                           compact_narrative=False) -> list:
    """Render all requested charts, explicit KPI/table facts and retained commentary."""
    from .pptx_export import _add_native_chart, _source_footer, _unit_label, _display_source_unit
    from adaptive_document_agent.document_model.metric_semantic_classifier import classify_metric, format_metric_display_value
    from adaptive_document_agent.document_model.period_semantic_validator import format_observation_period
    from pptx.util import Inches, Pt

    # Apply the same complete source-table layout to cached plans. All selected
    # observations remain visible; chart provenance stays in the original plan.
    from .presentation_source_cells import compact_source_table
    selected_ids = list(dict.fromkeys([
        *(oid for b in slide_plan.visual_blocks if b.role in {'table', 'kpi'} for oid in b.observation_ids),
        *(oid for c in charts for oid in c.observation_ids)]))
    selected = [index.get(oid) for oid in selected_ids if index.get(oid)]
    if charts and not preserve_charts and compact_source_table(selected):
        from adaptive_document_agent.models import PresentationVisualBlock
        table_blocks = [PresentationVisualBlock(role='table', observation_ids=selected_ids)]
        table_blocks.extend(b for b in slide_plan.visual_blocks if b.role == 'commentary')
        slide_plan = slide_plan.model_copy(update={'chart_ids': [], 'layout': 'data_overview',
            'observation_ids': selected_ids, 'visual_blocks': table_blocks})
        charts = []

    by_id = {c.id: c for c in charts}
    ordered = list(dict.fromkeys([cid for b in slide_plan.visual_blocks if b.role == "hero" for cid in b.chart_ids] + [c.id for c in charts]))
    charts = [by_id[cid] for cid in ordered]
    if slide_plan.theme_id and len(charts) == 3:
        from adaptive_document_agent.validation.layout_qa import _is_cramped_multi_chart_slide
        if _is_cramped_multi_chart_slide(slide_plan, by_id, index):
            return _paginate_chart_slide(presentation, slide_plan, (charts[:2], charts[2:]), result, index)
    chart_obs = {oid for c in charts for oid in c.observation_ids}
    explicit = [oid for b in slide_plan.visual_blocks if b.role in {"kpi", "table"} for oid in b.observation_ids]
    # References establish provenance, not a request to display every raw row.
    # Retain the legacy data-only fallback when no visual selection exists.
    legacy_data_layout = slide_plan.layout in {"chart_plus_kpis", "chart_with_data", "data_overview"}
    extra = ([oid for oid in slide_plan.observation_ids if oid not in chart_obs]
             if not slide_plan.visual_blocks and (not charts or legacy_data_layout) else [])
    support_ids = list(dict.fromkeys([*explicit, *extra]))
    support = [index.get(oid) for oid in support_ids if index.get(oid)]
    if any(o.value is None or not o.evidence or o.validation_status not in {"valid", "partially_valid"} for o in support):
        raise ValueError("Supporting KPI/table evidence is incomplete or invalid.")
    # Exact complete series already plotted need no second table. Never remove
    # only some periods of a supporting series: that would fragment its scope.
    # All original selected IDs remain in provenance and the native charts.
    if (support and slide_plan.layout != 'kpi_band'
            and not any(block.role == 'kpi' for block in slide_plan.visual_blocks)):
        from .composition_pagination import unplotted_table_ids
        retained = set(unplotted_table_ids(support_ids, chart_obs, index))
        support = [o for o in support if o.id in retained]
    insight_ids = list(dict.fromkeys(slide_plan.insight_ids + [iid for b in slide_plan.visual_blocks for iid in b.insight_ids]))
    insight_map = {i.id: i for i in result.insights}
    visible_insights = [iid for b in slide_plan.visual_blocks if b.role == "commentary" for iid in b.insight_ids]
    if not slide_plan.bullets and not visible_insights:
        visible_insights = insight_ids
    from .retained_display_copy import commentary_positions
    commentary = [*slide_plan.bullets, *(insight_map[i].narrative for i in visible_insights if i in insight_map)]
    text = "\n".join(commentary[i] for i in commentary_positions(slide_plan.message, commentary))
    if 'The source states, “' in text:
        # Use the source's own list markers and quotation boundaries. Keep
        # every printed word and amount in the same reading order.
        text = re.sub(r' (?=[•●▪] |The source states, “)', '\n', text)
    pages = sorted(set(slide_plan.source_pages) | {e.page for o in support for e in o.evidence}
                   | {e.page for c in charts for oid in [*c.observation_ids, *c.total_observation_ids] if index.get(oid) for e in index.get(oid).evidence}
                   | {e.page for iid in insight_ids if iid in insight_map for e in insight_map[iid].evidence})
    from .presentation_conventions import signed_expense_note, signed_expense_display
    convention = signed_expense_note(support + [index.get(oid) for oid in chart_obs if index.get(oid)])
    from .presentation_trajectory import scoped_direction_title, supported_subtitle
    from .presentation_share_claims import source_total_denominators
    denominators = getattr(presentation, '_ada_denominators', None)
    if denominators is None:
        denominators = source_total_denominators(result)
    # The sidebar candidate replaces a two-page split. Keep the leading
    # panel's caption from that split rather than selecting a different
    # analytical caption merely because both charts now fit together.
    caption_charts = charts[:1] if support_sidebar else charts
    from .retained_display_copy import is_source_authored_message
    display_message = (slide_plan.message.strip() if is_source_authored_message(result, slide_plan)
                       else supported_subtitle(slide_plan, caption_charts, index, denominators=denominators))
    from .presentation_labels import source_fact_caption
    for chart in charts:
        display_message = source_fact_caption(display_message,
            [index.get(oid) for oid in chart.observation_ids if index.get(oid)], denominators)
    # A generated continuation repeats the reviewed section heading; it does
    # not introduce a fresh directional claim needing a second body copy.
    scoped_title = (slide_plan.title if preserve_charts and slide_plan.title.endswith(' (continued)')
                    else scoped_direction_title(slide_plan.title, charts, index))
    if slide_plan.theme_id and result.presentation_topics and any(
            t.id == slide_plan.theme_id for t in result.presentation_topics.topics):
        from .presentation_section_titles import section_heading
        heading = section_heading(result, slide_plan)
        if heading:
            if (heading != scoped_title.removesuffix(' (continued)')
                    and scoped_title.strip() != display_message.strip()):
                # A chapter label changes layout, not the authored conclusion.
                # Preserve a displaced directional title in readable body copy.
                from .presentation_trajectory import _DIRECTION, _REVERSAL
                if _DIRECTION.search(scoped_title) or _REVERSAL.search(scoped_title):
                    text = '\n'.join(part for part in (scoped_title, text) if part)
            scoped_title = heading + (' (continued)' if slide_plan.title.endswith(' (continued)') else '')
    from .composition_data import uses_composition_data
    from .presentation_labels import composition_heading, composition_message
    if len(charts) == 1 and uses_composition_data(charts[0]):
        chart = charts[0]
        values = [index.get(oid) for oid in chart.observation_ids if index.get(oid)]
        totals = [index.get(oid) for oid in chart.total_observation_ids if index.get(oid)]
        scoped_title = composition_heading(scoped_title, chart, values, totals)
        display_message = composition_message(display_message, chart, values, totals)
    subtitle = "\n".join(part for part in (display_message, convention) if part)
    heading = scoped_title
    neutral_prompt = scoped_title in {'How do the reported values compare?', 'How do the cited measures compare?',
                                     'How do the reported values vary across the cited periods?'}
    if neutral_prompt:
        measures = list(dict.fromkeys(readable_chart_heading(chart.title) for chart in charts))
        measured = ' and '.join(measures)
        section = slide_plan.section_title.strip()
        neutral = bool(section and not re.search(r'\d|\?|\b(?:growth|rise|fall|rose|fell|grew|'
            r'increased?|decreased?|declined?|higher|lower|largest|smallest|all|every|complete|entire)\b', section, re.I))
        if neutral and len(_lines(section, 8.91, 32)) <= 2:
            heading = section
        elif measures:
            heading = measured if len(_lines(measured, 8.91, 32)) <= 2 else (
                measures[0] + (' and related measures' if len(measures) > 1 else ''))
    # A complete analytical claim may not fit the template's 32 pt title role.
    # Reuse the planner's section heading and place the claim in the subtitle
    # or commentary according to available space, without rewriting its meaning.
    from .presentation_labels import compact_section_heading
    from .presentation_section_titles import section_heading
    section = '' if neutral_prompt else compact_section_heading(section_heading(result, slide_plan, compact=True))
    title_lines = len(_lines(heading, 8.91, 32))
    if title_lines > 2 or (title_lines == 2 and section and section != heading
                           and len(_lines(section, 8.91, 32)) == 1):
        # A selected topic can itself be a full sentence. When neither authored
        # heading fits, name the plotted measures and keep the complete claim
        # visibly below it; never truncate an analytical statement to fit.
        measures = list(dict.fromkeys(readable_chart_heading(chart.title) for chart in charts))
        measured = " and ".join(measures)
        if len(_lines(measured, 8.91, 32)) > 2 and measures:
            measured = measures[0] + (" and related measures" if len(measures) > 1 else "")
        heading = section if section and len(_lines(section, 8.91, 32)) <= 2 else (
            measured if measured and len(_lines(measured, 8.91, 32)) <= 2 else "Reported measures")
        if len(charts) == 1 and uses_composition_data(charts[0]):
            heading = composition_heading(heading, charts[0], values, totals)
        if slide_plan.title.endswith(" (continued)") and not heading.endswith(' (continued)'):
            heading += " (continued)"
        if title_lines > 2:
            subtitle = "\n".join(part for part in (
                display_message if display_message and ("?" in scoped_title or (
                    display_message != slide_plan.message.strip() and '?' not in slide_plan.message)) else scoped_title,
                convention) if part)
        elif (not neutral_prompt and scoped_title.strip() != heading.strip()
              and scoped_title.strip() != display_message.strip()):
            # Compact a two-line heading without overwriting the planner's
            # fuller analysis message. Preserve its separate title visibly too.
            text = "\n".join(part for part in (scoped_title, text) if part)
    convention_h = 0.0
    if len(_lines(subtitle, 8.91, 18)) > 3 and convention:
        subtitle = subtitle.removesuffix("\n" + convention)
        convention_h = len(_lines(convention, presentation.slide_width.inches - 1.1, 12)) * 12 / 72 * 1.22 + .12
    subtitle, subtitle_overflow = _split_header_subtitle(subtitle)
    if subtitle_overflow:
        text = "\n".join(part for part in (subtitle_overflow, text) if part)
    from .presentation_context_notes import slide_context_notes
    context_notes = slide_context_notes(result, slide_plan, charts, index,
                                      definitions=getattr(presentation, "_ada_ratio_definitions", None))
    context_copy = "\n".join(context_notes)
    context_h = (len(_lines(context_copy, presentation.slide_width.inches - 1.1, 11))
                 * 14 / 72 + .12) if context_copy else 0
    if compact_header and len(charts) == 1:
        # Use the existing source-bound panel label as the compact heading;
        # moving authored copy is a geometry change, never a semantic rewrite.
        chart = charts[0]
        values = [index.get(oid) for oid in chart.observation_ids if index.get(oid)]
        panel_heading = readable_chart_heading(qualify_heading(chart.title, values),
                                               composition=uses_composition_data(chart))
        if uses_composition_data(chart):
            totals = [index.get(oid) for oid in chart.total_observation_ids if index.get(oid)]
            panel_heading = composition_heading(panel_heading, chart, values, totals)
        from .presentation_labels import source_share_heading
        panel_heading = source_share_heading(panel_heading, values, denominators)
        if len(_lines(panel_heading, 8.91, 32)) <= 2:
            moved = [part for part in (heading, subtitle, text) if part and part != panel_heading]
            text = '\n'.join(dict.fromkeys(moved))
            heading, subtitle = panel_heading, ''
    from .presentation_section_titles import source_scoped_heading
    page_title = source_scoped_heading(heading, support + [index.get(oid) for oid in chart_obs if index.get(oid)])
    slide, top = _base(presentation, page_title, subtitle)
    slide.name = f"composed_{slide_plan.layout}"
    reference_ids = set(slide_plan.observation_ids) | chart_obs | set(support_ids)
    reference_ids.update(oid for b in slide_plan.visual_blocks for oid in b.observation_ids)
    reference_ids.update(oid for c in charts for oid in c.total_observation_ids)
    # Keep exact values, qualifiers and page-level evidence recoverable without
    # turning supporting references into duplicate audience-facing pages.
    note_record = {
        "slide_id": slide_plan.id,
        "planned_title": slide_plan.title,
        "analytical_question": slide_plan.message,
        "observations": [index.get(oid).model_dump(mode="json") for oid in sorted(reference_ids) if index.get(oid)],
        "insights": [insight_map[i].model_dump(mode="json") for i in insight_ids if i in insight_map],
        "source_pages": pages,
        "context_notes": context_notes,
    }
    from .presentation_display_plan import corroboration_record
    corroborating = corroboration_record(slide_plan, index)
    if corroborating:
        note_record["corroborating_evidence"] = corroborating
    slide.notes_slide.notes_text_frame.text = json.dumps(note_record, ensure_ascii=False, indent=2)
    from .chart_space import chart_space_requirements, composition_plot_height
    spaces = {chart.id: chart_space_requirements(chart,
        [index.get(oid) for oid in chart.observation_ids if index.get(oid)],
        [index.get(oid) for oid in chart.total_observation_ids if index.get(oid)]) for chart in charts}
    geometry = compose_geometry(presentation.slide_width.inches, presentation.slide_height.inches, top, len(charts),
        layout=slide_plan.layout, has_support=bool(support) and not full_width_chart,
        has_commentary=bool(text) and not full_width_chart, commentary_text=text,
        bottom_reserve=convention_h + context_h, chart_min_widths=[spaces[c.id][0] for c in charts],
        # A capacity retry must reclaim vertical plot space too. The complete
        # displaced header goes beside the plot even if it is a short caption.
        prefer_side_commentary=compact_header, support_sidebar=support_sidebar)
    lower_copy = None
    copy_type = {}
    if compact_narrative:
        from .chart_commentary_layout import chart_copy_geometry
        if support or not text or len(charts) != 1:
            raise _ChartCapacityError('The alternate layout requires one chart and narrative only.')
        geometry, lower_copy = chart_copy_geometry(geometry, top, spaces[charts[0].id],
            presentation.slide_height.inches - 1.02 - context_h - convention_h)
        copy_type = dict(size=14, leading=17)
    if context_h:
        context = _put_text(slide, context_copy,
            Rect(.55, presentation.slide_height.inches - 1.02 - context_h - convention_h + .04,
                 presentation.slide_width.inches - 1.1, context_h - .04), size=11, color=MUTED)
        context.name = "source_context:definitions_and_limits"
        for paragraph in context.text_frame.paragraphs:
            paragraph.line_spacing = Pt(14)
    if convention_h:
        _put_text(slide, convention, Rect(.55, presentation.slide_height.inches - 1.02 - convention_h + .06,
                  presentation.slide_width.inches - 1.1, convention_h - .06), size=12, color=MUTED)
    view = getattr(presentation, '_ada_spotlights', {}).get(slide_plan.id)
    if view and len(charts) == 3 and not support and set(ordered) == set(slide_plan.chart_ids):
        from .composition_spotlight import draw_spotlight
        bottom = presentation.slide_height.inches - 1.02 - context_h - convention_h
        if draw_spotlight(slide, view, top, bottom, presentation.slide_width.inches, text):
            note_record['composition_share'] = dict(category=view.category, periods=view.periods,
                shares=view.shares, share_of_total_growth=view.growth_contribution, denominator_ids=view.total.observation_ids,
                component_ids=view.stack.observation_ids, table=view.stack.composition_table_id)
            slide.notes_slide.notes_text_frame.text = json.dumps(note_record, ensure_ascii=False, indent=2)
            footnote = _source_footer(pages)
            if any('*' in format_observation_period(o) for o in view.parts + view.totals):
                footnote += ' | * Unaudited'
            _put_text(slide, footnote, geometry.footer, size=FOOTNOTE_PT, color=MUTED)
            return [slide]
    headings = []
    for chart in charts:
        heading = next((b.title for b in slide_plan.visual_blocks if b.chart_ids == [chart.id] and b.title), chart.title)
        values = [index.get(oid) for oid in chart.observation_ids if index.get(oid)]
        qualified = {display_metric_name(o) for o in values}
        if chart.bound_measure_heading:
            heading = chart.bound_measure_heading
        elif len(qualified) == 1 and not any(o.category_dimensions for o in values) and any(o.parent_section or o.dimensions.get("section") for o in values):
            heading = next(iter(qualified))
        from .composition_data import uses_composition_data
        if uses_composition_data(chart):
            totals = [index.get(oid) for oid in chart.total_observation_ids if index.get(oid)]
            heading = composition_heading(heading, chart, values, totals)
        heading = readable_chart_heading(qualify_heading(heading, values),
                                         composition=uses_composition_data(chart))
        from .presentation_labels import source_share_heading
        heading = source_share_heading(heading, values, denominators)
        heading = re.sub(r"(?i)^Adjusted for Adjusted\b", "Adjusted", heading)
        headings.append(re.sub(r"(?i)\b(margin|ratio|share)\s+\1\b", r"\1", heading))
    # The compact page title already names a single chart. On the final
    # full-width retry, do not repeat that same heading above the plot.
    repeated_heading = (full_width_chart and len(headings) == 1
                        and headings[0].strip().casefold() == page_title.strip().casefold())
    shared_heading_h = 0 if repeated_heading else max([.28] + [
        len(_lines(t, r.w, CHART_TITLE_PT)) * CHART_TITLE_PT / 72 * 1.22
        for t, r in zip(headings, geometry.charts)])
    from .chart_comparison_layout import align_comparison_axes, split_change_caption
    comparison_panels = []
    for chart, rect, title in zip(charts, geometry.charts, headings):
        values = [index.get(oid) for oid in chart.observation_ids if index.get(oid)]
        qualified = {display_metric_name(o) for o in values}
        # Retain an explicitly extracted parent even when the planned short
        # label names only the child. Do not turn grants into expense metrics.
        if (not chart.bound_measure_heading and not uses_composition_data(chart)
                and len(qualified) == 1 and not any(o.category_dimensions for o in values)
                and any(o.parent_section or o.dimensions.get("section") for o in values)):
            title = re.sub(r"(?i)^Adjusted for Adjusted\b", "Adjusted", next(iter(qualified)))
        from .composition_data import uses_composition_data
        title = readable_chart_heading(re.sub(r"(?i)\b(margin|ratio|share)\s+\1\b", r"\1", title),
                                       composition=uses_composition_data(chart))
        title = source_share_heading(title, values, denominators)
        title_lines = _lines(title, rect.w, CHART_TITLE_PT)
        if len(title_lines) > 3:
            raise _ChartCapacityError(f"Chart title exceeds readable capacity: {chart.id}")
        heading_h = shared_heading_h
        if heading_h:
            _put_text(slide, title, Rect(rect.x, rect.y, rect.w, heading_h), size=CHART_TITLE_PT, bold=True)
        totals = [index.get(oid) for oid in chart.total_observation_ids if index.get(oid)]
        from .presentation_chart_annotation import chart_change_annotation
        change = chart_change_annotation(chart, index,
                                         scope_text=f"{slide_plan.title} {slide_plan.message} {slide_plan.section_title}")
        inline_change = full_width_chart and chart.chart_type == 'stacked_percent' and bool(change)
        change_width = rect.w - 1.6 if inline_change else rect.w
        change_lines = _lines(change, change_width, 10) if change else []
        if len(change_lines) > 2:
            change, change_lines = "", []
        change_h = len(change_lines) * .17
        # The fixed Share (%) unit and the complete change annotation fit on
        # one row in a full-width composition; do not stack two thin bands.
        chart_offset = (heading_h + max(.20, change_h) + .06 if inline_change
                        else heading_h + .22 + (change_h + .06 if change else 0))
        bounds = (rect.x, rect.y + chart_offset, rect.w, rect.h - chart_offset)
        if bounds[3] < 1.25:
            raise _ChartCapacityError(f"Chart labels cannot fit on slide {slide_plan.id}: {chart.id}; split the planned charts into additional slides.")
        minimum_width, minimum_height, categories = spaces[chart.id]
        plot_height = (composition_plot_height(bounds, categories, compact=rect.w < 4.5)
                       if categories else bounds[3])
        if rect.w + 1e-6 < minimum_width or plot_height + 1e-6 < minimum_height:
            raise _ChartCapacityError(
                f'Chart plot area is too small after labels and legend: {chart.id}', chart.id)
        scale, scale_label = _add_native_chart(slide, chart, values, bounds, compact=rect.w < 4.5, totals=totals)
        unit = "Share (%)" if chart.chart_type == "stacked_percent" else _unit_label(values, scale_label)
        if chart.chart_type in {"doughnut", "pie"}:
            unit = f"{values[0].period} | {unit}"
        _put_text(slide, unit, Rect(rect.x, rect.y + heading_h, 1.4 if inline_change else rect.w, 0.20),
                  size=FOOTNOTE_PT, color=MUTED)
        native = next(s for s in reversed(list(slide.shapes)) if s.has_chart)
        native.name = f"chart:{chart.id}"
        if chart.chart_type in {'line', 'bar'} and not uses_composition_data(chart):
            comparison_panels.append((native.chart, values, scale, unit, bounds))
        parts = split_change_caption(change, unit) if change and not inline_change else None
        # Use the existing caption band. Keep the original text treatment for narrow
        # panels, multi-line explanations and changes with long compound units.
        if (parts and change_h > 0 and len(_lines(parts[0], rect.w * .57, 10)) == 1
                and len(_lines(parts[1], rect.w * .41, 14)) == 1 and chart_offset + .06 < rect.h - 1.25):
            y = rect.y + heading_h + .20
            _put_text(slide, parts[1], Rect(rect.x, y, rect.w * .41, chart_offset - heading_h - .20),
                      size=14, color=PURPLE, bold=True).name = f"annotation-value:{chart.id}"
            _put_text(slide, parts[0], Rect(rect.x + rect.w * .43, y + .025, rect.w * .57, change_h),
                      size=10, color=MUTED).name = f"annotation:{chart.id}"
        elif change:
            _put_text(slide, change, Rect(rect.x + (1.6 if inline_change else 0),
                      rect.y + heading_h + (0 if inline_change else .22), change_width, change_h),
                      size=10, bold=True, color=PURPLE).name = f"annotation:{chart.id}"
    align_comparison_axes(comparison_panels)

    def draw_support(owner, items, rect, table=False):
        def support_period(item):
            period = format_observation_period(item)
            if period:
                return period
            column = next((e.column_label for e in item.evidence if e.column_label), '')
            return 'Unspecified' + (f' ({column})' if column else '')
        # Keep a compact period series together. If stacked KPI cards do not
        # fit, use a readable complete table in the SAME slot before paginating.
        horizontal = rect.w > 5.5
        capacity = min(4, max(1, int(rect.w / 2.1))) if horizontal else max(1, int(rect.h / 0.98))
        from .presentation_evidence import evidence_groups
        if table:
            # Collapse only exact corroborating values in the visible table.
            # Every original ID and source remains in the slide's notes above.
            displayed = []
            for group in evidence_groups(items):
                seen_values = set()
                for o in group:
                    key = (o.period, o.period_start, o.period_end, o.as_of_date,
                           o.value, o.audited_status, o.id if not o.period else None)
                    if key not in seen_values:
                        seen_values.add(key)
                        displayed.append(o)
            items = displayed
        compact_rows = ((not table and len(items) > capacity)
                        or (table and not horizontal and items))
        if compact_rows and len(evidence_groups(items)) == 1:
            name = qualified_metric_name(items[0])
            title_h = len(_lines(name, rect.w, 14)) * .24 + .12
            rows = [("Period", "Value", .4)]
            for o in items:
                semantic = classify_metric(name, unit=o.unit, raw_unit=o.raw_unit, value=o.value)
                value = format_metric_display_value(o.raw_value, o.value, semantic, raw_unit=_display_source_unit(o), currency=o.currency, compact=True)
                value = signed_expense_display(o, value)
                period = support_period(o)
                height = max(.38, max(len(_lines(period, rect.w * .50 - .15, 14)), len(_lines(value, rect.w * .50 - .15, 14))) * .24 + .12)
                rows.append((period, value, height))
            if title_h + sum(row[2] for row in rows) <= rect.h:
                _put_text(owner, name, Rect(rect.x, rect.y, rect.w, title_h), size=14, bold=True)
                shape = owner.shapes.add_table(len(rows), 2, Inches(rect.x), Inches(rect.y + title_h), Inches(rect.w), Inches(sum(row[2] for row in rows)))
                shape.name = "table:" + ",".join(o.id for o in items)
                shape.table.columns[0].width = Inches(rect.w * .50)
                shape.table.columns[1].width = Inches(rect.w * .50)
                for i, (period, value, height) in enumerate(rows):
                    shape.table.rows[i].height = Inches(height)
                    for j, content in enumerate((period, value)):
                        cell = shape.table.cell(i, j)
                        cell.text = content
                        for p in cell.text_frame.paragraphs:
                            p.font.name, p.font.size = FONT, Pt(14)
                return []
        if table:
            # Several complete series on the same periods share one matrix.
            # Do not join unknown, conflicting or incompatible period groups.
            groups = evidence_groups(items)
            period_sets = [tuple(format_observation_period(o) for o in group) for group in groups]
            from .composition_pagination import matching_duration_ranges, sparse_period_columns
            same_periods = (period_sets and all(p == period_sets[0] for p in period_sets)
                            and matching_duration_ranges(groups))
            sparse_periods = False
            period_columns = period_sets[0] if period_sets else ()
            if horizontal and len(groups) > 1 and not same_periods:
                # Resolved dates or comparable durations can share a sparse grid. Empty
                # intersections never supply a value, period or new comparison.
                union = sparse_period_columns(groups)
                if union:
                    period_columns, sparse_periods = union, True
            if (horizontal and len(groups) > 1 and period_sets
                    and (same_periods or sparse_periods)
                    and all(period_sets[0]) and len(set(period_sets[0])) == len(period_sets[0])
                    and len(period_sets[0]) <= 6):
                cells = [["Metric", *period_columns]]
                has_literal_empty = False
                unretained_cells = []
                for group in groups:
                    name = qualified_metric_name(group[0])
                    by_period = {}
                    for o in group:
                        semantic = classify_metric(name, unit=o.unit, raw_unit=o.raw_unit, value=o.value)
                        value = format_metric_display_value(o.raw_value, o.value, semantic,
                            raw_unit=_display_source_unit(o), currency=o.currency, compact=True)
                        by_period[format_observation_period(o)] = signed_expense_display(o, value)
                    from .presentation_source_cells import literal_empty_source_cell
                    values = []
                    for p in period_columns:
                        literal = literal_empty_source_cell(group, p, result) if p not in by_period else None
                        has_literal_empty = has_literal_empty or literal is not None
                        values.append(by_period.get(p, literal or '—'))
                        if p not in by_period and literal is None:
                            unretained_cells.append((len(cells), len(values)))
                    cells.append([name, *values])
                if has_literal_empty:
                    for row, column in unretained_cells:
                        cells[row][column] = 'Not retained'
                widths, wrapped, heights = _period_table_layout(cells, rect.w, .48)
                if sum(heights) + (.24 if sparse_periods else 0) <= rect.h:
                    shape = owner.shapes.add_table(len(cells), len(widths), Inches(rect.x), Inches(rect.y), Inches(rect.w), Inches(sum(heights)))
                    shape.name = "table:" + ",".join(o.id for o in items)
                    for j, w in enumerate(widths):
                        shape.table.columns[j].width = Inches(w)
                    for i, row in enumerate(wrapped):
                        shape.table.rows[i].height = Inches(heights[i])
                        for j, value in enumerate(row):
                            cell = shape.table.cell(i, j)
                            cell.text = value
                            cell.text_frame.word_wrap = True
                            for p in cell.text_frame.paragraphs:
                                p.font.name, p.font.size = FONT, Pt(14)
                    if sparse_periods:
                        _put_text(owner, ('Source dashes/N/A are reproduced literally, not zero. Not retained = no bound source cell.'
                                         if has_literal_empty else '— = no retained source value for this metric and period.'),
                                  Rect(rect.x, rect.y + sum(heights) + .04, rect.w, .20),
                                  size=FOOTNOTE_PT, color=MUTED)
                    return []
            # A short single-series support band shows ALL periods horizontally,
            # rather than losing intermediate changes or creating a near-empty continuation.
            if (horizontal and 1 < len(items) <= 6 and len(evidence_groups(items)) == 1
                    and all(format_observation_period(o) for o in items)
                    and len({format_observation_period(o) for o in items}) == len(items)
                    and matching_duration_ranges([items])):
                name = qualified_metric_name(items[0])
                name = re.sub(r"(?i)^Adjusted for Adjusted\b", "Adjusted", name)
                cells = [["Metric", *[format_observation_period(o) for o in items]], [name]]
                for o in items:
                    semantic = classify_metric(name, unit=o.unit, raw_unit=o.raw_unit, value=o.value)
                    display = format_metric_display_value(o.raw_value, o.value, semantic,
                        raw_unit=_display_source_unit(o), currency=o.currency, compact=True)
                    cells[1].append(signed_expense_display(o, display))
                widths, wrapped, heights = _period_table_layout(cells, rect.w, .34)
                if sum(heights) <= rect.h:
                    shape = owner.shapes.add_table(2, len(items) + 1, Inches(rect.x), Inches(rect.y), Inches(rect.w), Inches(sum(heights)))
                    shape.name = "table:" + ",".join(o.id for o in items)
                    for j, w in enumerate(widths):
                        shape.table.columns[j].width = Inches(w)
                    for i, row in enumerate(wrapped):
                        shape.table.rows[i].height = Inches(heights[i])
                        for j, value in enumerate(row):
                            cell = shape.table.cell(i, j)
                            cell.text = value
                            cell.text_frame.word_wrap = True
                            for p in cell.text_frame.paragraphs:
                                p.font.name, p.font.size = FONT, Pt(14)
                    return []
            # A short band must not peel off one period of a small complete
            # series. The continuation can show the entire comparison.
            if (rect.h < 2 and 1 < len(items) <= 6 and len(evidence_groups(items)) == 1
                    and matching_duration_ranges([items])
                    and all(format_observation_period(o) for o in items)
                    and len({format_observation_period(o) for o in items}) == len(items)):
                return items
            # Reserve enough period width for intact source labels. A narrow
            # support slot must not split a year token across physical lines.
            period_width = rect.w * .20
            period_tokens = [token for o in items for token in support_period(o).split()]
            while period_width < min(2.0, rect.w * .35) and any(
                    len(_lines(token, period_width - .30, 14)) > 1 for token in period_tokens):
                period_width += .05
            remaining_width = rect.w - period_width
            widths = (remaining_width * .625, period_width, remaining_width * .375)
            cells = []
            for o in items:
                name = qualified_metric_name(o)
                semantic = classify_metric(name, unit=o.unit, raw_unit=o.raw_unit, value=o.value)
                display = format_metric_display_value(o.raw_value, o.value, semantic, raw_unit=_display_source_unit(o), currency=o.currency, compact=True)
                display = signed_expense_display(o, display)
                period_label = support_period(o)
                cells.append((name, period_label, display))
            from .composition_pagination import table_row_cut
            narrow = rect.w < presentation.slide_width.inches - 1.11
            from .table_typography import exact_table_layout
            # A standalone full-width table may use spare space for readability.
            # Continuations retain the first page's base size, so a long table
            # cannot end in an arbitrarily enlarged final fragment.
            font_size, rows, heights = exact_table_layout(cells, widths, rect.h,
                enlarge=owner is slide and not charts and not text and not narrow)
            keep = table_row_cut(heights[1:], rect.h - heights[0],
                [len(group) for group in evidence_groups(items)], narrow=narrow)
            shown, rows, heights = items[:keep], rows[:keep], heights[:keep + 1]
            if not shown:
                if rect.h < 2 or narrow:
                    return items
                raise ValueError("Exact-data row exceeds readable page capacity; shorten its display label without changing evidence.")
            shape = owner.shapes.add_table(len(shown) + 1, 3, Inches(rect.x), Inches(rect.y), Inches(rect.w), Inches(sum(heights)))
            shape.name = "table:" + ",".join(o.id for o in shown)
            table_obj = shape.table
            for column, width in zip(table_obj.columns, widths):
                column.width = Inches(width)
            for j, label in enumerate(("Metric", "Period", "Value")):
                table_obj.cell(0, j).text = label
            for i, cells in enumerate(rows, 1):
                for j, label in enumerate(cells):
                    table_obj.cell(i, j).text = label
            for row, h in zip(table_obj.rows, heights):
                row.height = Inches(h)
                for cell in row.cells:
                    cell.text_frame.word_wrap = True
                    for p in cell.text_frame.paragraphs:
                        p.font.name = FONT
                        p.font.size = Pt(font_size)
            return items[len(shown):]
        shown = items[:capacity]
        for i, o in enumerate(shown):
            w = (rect.w - GUTTER * (len(shown) - 1)) / len(shown) if horizontal else rect.w
            x = rect.x + i * (w + GUTTER) if horizontal else rect.x
            y = rect.y if horizontal else rect.y + i * 0.98
            name = qualified_metric_name(o)
            semantic = classify_metric(name, unit=o.unit, raw_unit=o.raw_unit, value=o.value)
            value = format_metric_display_value(o.raw_value, o.value, semantic, raw_unit=_display_source_unit(o), currency=o.currency, compact=True)
            value = signed_expense_display(o, value)
            if len(_lines(name, w - .14, 11)) > 2 or len(_lines(value, w - .14, 20)) > 1:
                return items[i:]  # Preserve long-label facts on a continuation table.
            from .pptx_export import _rule
            from .presentation_style import chart_color
            accent = chart_color(name, getattr(presentation, "_ada_colors", {}))
            _rule(owner, x, y, .035, .88, accent)
            _put_text(owner, name, Rect(x + .14, y, w - .14, 0.35), size=11, color=MUTED)
            shape = _put_text(owner, value, Rect(x + .14, y + 0.37, w - .14, 0.34), size=20, bold=True, color=accent)
            if shape is not None:
                shape.name = f"kpi:{o.id}"
            _put_text(owner, format_observation_period(o), Rect(x + .14, y + 0.74, w - .14, 0.18), size=FOOTNOTE_PT, color=MUTED)
        return items[capacity:]

    table_ids = {oid for b in slide_plan.visual_blocks if b.role == "table" for oid in b.observation_ids}
    kpi_ids = {oid for b in slide_plan.visual_blocks if b.role == "kpi" for oid in b.observation_ids}
    support_start = len(slide.shapes)
    if full_width_chart:
        overflow = support
    elif support and table_ids and kpi_ids:
        kpis = [o for o in support if o.id in kpi_ids]
        rows = [o for o in support if o.id in table_ids or o.id not in kpi_ids]
        rect = geometry.support
        if rect.h >= 2.5:
            kpi_h = 0.98 if rect.w > 5.5 else min(1.96, 0.98 * len(kpis))
            overflow = draw_support(slide, kpis, Rect(rect.x, rect.y, rect.w, kpi_h))
            overflow += draw_support(slide, rows, Rect(rect.x, rect.y + kpi_h + GUTTER, rect.w, rect.h - kpi_h - GUTTER), table=True)
        else:
            # Keep the requested KPI role on the main page; continue exact-data
            # rows separately instead of collapsing both roles into one table.
            overflow = draw_support(slide, kpis, rect) + rows
    else:
        overflow = draw_support(slide, support, geometry.support, table=bool(table_ids)) if support else []
    commentary_rect = geometry.commentary
    side_commentary = bool(charts) and all(
        commentary_rect is not None and (commentary_rect.x >= c.x + c.w or commentary_rect.x + commentary_rect.w <= c.x)
        for c in geometry.charts)
    if support and text and (not charts or side_commentary) and commentary_rect.y > geometry.support.y + geometry.support.h:
        # Reclaim unused support height before adding a prose-only continuation.
        used_bottom = max((s.top.inches + s.height.inches for s in list(slide.shapes)[support_start:]), default=geometry.support.y)
        new_top = min(commentary_rect.y, used_bottom + GUTTER)
        commentary_rect = Rect(commentary_rect.x, new_top, commentary_rect.w,
                               commentary_rect.y + commentary_rect.h - new_top)
    remaining = text if full_width_chart else _put_commentary(slide, text, commentary_rect, **copy_type) if text else ""
    if remaining and lower_copy is not None:
        remaining = _put_commentary(slide, remaining, lower_copy, **copy_type)
    visible_observations = support + [index.get(oid) for oid in chart_obs if index.get(oid)]
    footnote = _source_footer(pages)
    if any("*" in format_observation_period(o) for o in visible_observations):
        footnote += " | * Unaudited"
    _put_text(slide, footnote, geometry.footer, size=FOOTNOTE_PT, color=MUTED)
    slides = [slide]
    while overflow or remaining:
        continuation, ctop = _base(presentation, page_title + " (continued)", convention)
        continuation.name = "composed_continuation"
        bottom = presentation.slide_height.inches - 1.02
        full = Rect(0.55, ctop, presentation.slide_width.inches - 1.1, bottom - ctop)
        if overflow:
            overflow = draw_support(continuation, overflow, full, table=True)
            used_bottom = max((s.top.inches + s.height.inches for s in continuation.shapes if s.name.startswith("table:")), default=ctop)
            text_top = used_bottom + GUTTER
            if not overflow and remaining and bottom - text_top >= .75:
                remaining = _put_commentary(continuation, remaining, Rect(full.x, text_top, full.w, bottom - text_top))
        elif remaining:
            remaining = _put_commentary(continuation, remaining, full, **copy_type)
        _put_text(continuation, footnote, geometry.footer, size=FOOTNOTE_PT, color=MUTED)
        slides.append(continuation)
    return slides


def _inside_open_centre(plot, text) -> bool:
    """A native ring has a blank centre. Keep collision checks for every other pair, including labels."""
    if (plot.name != "chart:source-category" or not plot.has_chart or not text.has_text_frame
            or text.name not in {"composed:figure-centre-"+key for key in ("title", "value", "unit")}):
        return False
    from math import hypot
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.oxml.ns import qn
    chart = plot.chart
    if (chart.chart_type != XL_CHART_TYPE.DOUGHNUT or chart.has_legend or chart.has_title
            or plot.width != plot.height):
        return False
    hole = chart.plots[0]._element.find(qn("c:holeSize"))
    if hole is None or hole.get("val") != "67":
        return False
    # Allow for the outer plot padding on all sides.
    cx, cy = plot.left+plot.width/2, plot.top+plot.height/2
    return all(hypot(cx-x, cy-y) <= .30*plot.width for x in (text.left, text.left+text.width)
               for y in (text.top, text.top+text.height))


def validate_composed_geometry(presentation) -> None:
    """Block actual out-of-bounds or overlapping composition objects before save.

    Template background shapes intentionally overlap. Only owned content objects
    enter this check; rendered visual review remains a separate quality gate.
    """
    from .qa_reporter import CriticalQAError
    tolerance = 0.025 * 914400
    for slide in presentation.slides:
        if not slide.name.startswith("composed_"):
            continue
        shapes = [s for s in slide.shapes if s.name.startswith(("composed:", "chart:", "kpi:", "table:"))]
        for shape in shapes:
            if (shape.left < -tolerance or shape.top < -tolerance
                    or shape.left + shape.width > presentation.slide_width + tolerance
                    or shape.top + shape.height > presentation.slide_height + tolerance):
                raise CriticalQAError(f"Composed slide content is outside the page: {shape.name}")
        for i, a in enumerate(shapes):
            for b in shapes[i + 1:]:
                overlap_w = min(a.left + a.width, b.left + b.width) - max(a.left, b.left)
                overlap_h = min(a.top + a.height, b.top + b.height) - max(a.top, b.top)
                if overlap_w > tolerance and overlap_h > tolerance:
                    if _inside_open_centre(a, b) or _inside_open_centre(b, a):
                        continue
                    raise CriticalQAError(f"Composed slide content overlaps: {a.name}, {b.name}")
