"""One physical slide per approved question, with exact native evidence in speaker notes."""
from collections import Counter
import json

from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt

from adaptive_document_agent.agent.guided.display import display_content
from adaptive_document_agent.agent.guided.reading import Reading
from adaptive_document_agent.agent.guided.rows import row_choices
from .fourier_brand import DEEP_PURPLE, PRIMARY, MUTED, TEXT
from .guided_exhibits import FONT, NATIVE_KIND, chart, planned_kind, table
from .guided_typography import (
    balance, displayed_exhibit_layout, displayed_text_frame, exhibit_note, point_copy, stacked_text,
    text_columns, text_label_copy,
)
from .guided_workbook import verify_workbook
from .pptx_export import _base_slide, _text, _number_slides
from .presentation_style import deck_color_map
from .presentation_body_budget import DATA_INDEX_TAG, slide_counts
from .presentation_export_trace import clear_trace, record_section


def _box(slide, key, value, x, y, w, h, size, color=TEXT, bold=False, align="left", *, line_spacing=1.08):
    if not value:
        return
    box = _text(slide, value, x, y, w, h, size=size, color=color, bold=bold, font=FONT, align=align)
    box.name = "composed:" + key
    frame = box.text_frame
    frame.auto_size = MSO_AUTO_SIZE.NONE
    paragraph = frame.paragraphs[0]
    # Approved text is immutable. Avoid generic English title rewriting.
    paragraph.text = value
    paragraph.space_after = paragraph.space_before = Pt(0)
    paragraph.line_spacing = line_spacing


def _cover(slide, item):
    name = balance(item["subject"], 6.68, 36)
    # Keep short and multi-line subject names visually anchored to the subtitle.
    from .text_capacity import wrap_copy
    lines = len(wrap_copy(name.replace("\v", "\n"), 6.52, 36))
    top = 4.02 - .66 * max(1, lines)
    _box(slide, "subject", name, .35, top, 6.68, 4.16 - top, 36, TEXT, True)
    _box(slide, "title", item["title"], .37, 4.25, 6.4, .61, 26, PRIMARY)
    _box(slide, "dated", item["dated"], .37, 5.04, 6.5, .69, 16, MUTED)


def _body(slide, item, colors):
    if item.get("pair"):
        from .paired_render import render_pair
        render_pair(slide, item, colors)
        return
    if item.get("figure"):
        from .category_pages import render_category
        render_category(slide, item)
        return
    grid = item["grid"]
    points = item["points"]
    if grid:
        layout = displayed_exhibit_layout(item)
        heights = layout.heights
        extra = layout.extra
        shift = layout.top_shift
        inset = .12 if layout.wide_side or layout.table_label_width else 0.
        if item["display"] == "chart":
            _box(slide, "unit", grid["unit"], .43 - inset, 1.76 - shift, layout.unit_width or 6.72 - extra,
                 .36, 16, TEXT, True)
            chart(slide, grid, colors, width=6.85 - extra, below=layout.below,
                  bottom_shift=layout.bottom_shift, top_shift=shift, compact=layout.two_below,
                  left=.37 - inset)
        else:
            table(slide, grid, below=layout.below, bottom_shift=layout.bottom_shift, top_shift=shift,
                  label_width=layout.table_label_width)
        if layout.unit_width:
            position = (.43 - inset + layout.unit_width + .15, 1.82 - shift, layout.assurance_width, .27)
        else:
            position = (.43 - inset, (4.94 - layout.bottom_shift if layout.below else 5.77) - shift,
                        layout.assurance_width, .43)
        _box(slide, "assurance", exhibit_note(grid["note"], layout.assurance_width), *position, 10, MUTED)
        top = 1.76 - shift if len(points) == 3 else 1.82
        if layout.compact_labels:
            top = 1.35
    else:
        body_width, heights = displayed_text_frame(points, title=item["title"], headline=item["headline"])
        label_left, label_width, text_left = text_columns(body_width)
        top = 1.41 if stacked_text(body_width) else 1.82
    for index, point in enumerate(points):
        y, delta = top + sum(heights[:index]), heights[index]
        if grid and layout.is_below(index):
            if layout.two_below:
                if index == 1:
                    delta -= .06
            else:
                y = 5.45 - layout.bottom_shift - shift
            width = layout.width_for(index)
            label_left, label_width, text_left = text_columns(width)
            _box(slide, f"label-{index}", point["label"], label_left, y, label_width,
                 delta, 18, DEEP_PURPLE, True)
            _box(slide, f"text-{index}", point_copy(point["text"], False, width=width),
                 text_left, y, width, delta, 16, line_spacing=1.0 if layout.single_spaced else 1.08)
        elif grid:
            label_height, body_offset, overhead = layout.side_spacing
            _box(slide, f"label-{index}", point["label"], layout.side_left, y, layout.width,
                 label_height, 18, DEEP_PURPLE, True, line_spacing=1.0 if layout.compact_labels else 1.08)
            _box(slide, f"text-{index}", point_copy(point["text"], True, width=layout.width),
                 layout.side_left, y + body_offset, layout.width, delta - overhead, 16,
                 line_spacing=1.0 if layout.single_spaced else 1.08)
        elif stacked_text(body_width):
            _box(slide, f"label-{index}", point["label"], label_left, y, label_width, .37, 18, PRIMARY, True)
            _box(slide, f"text-{index}", point_copy(point["text"], False, width=body_width),
                 text_left, y + .4, body_width, delta - .45, 16, line_spacing=1.0)
        else:
            label = text_label_copy(point["label"], body_width)
            _box(slide, f"label-{index}", label, label_left, y, label_width,
                 delta - .08, 18, PRIMARY, True, line_spacing=1.0 if "\v" in label else 1.08)
            _box(slide, f"text-{index}", point_copy(point["text"], False, width=body_width),
                 text_left, y, body_width, delta - .08, 16)


def _directory(slide, item):
    entries = item["directory"]
    _box(slide, "title", item["title"], .30, .27, 9.06, .62, 32, TEXT, True)
    _box(slide, "method", item["method"], .30, .97, 11.68, .43, 18, PRIMARY)
    step = 4.62 / len(entries)
    for i, (title, numbers) in enumerate(entries):
        y = 1.47 + step * i
        _box(slide, f"topic-{i}", title, .38, y, 2.4, step - .01, 12, DEEP_PURPLE, True)
        _box(slide, f"refs-{i}", numbers, 2.85, y, 4.28, step - .01,
             10 if len(numbers) > 36 else 12)
    _box(slide, "basis", item["basis"], .39, 6.21, 11.03, .33, 11, MUTED)


def _notes(section, report, reading, rows):
    from adaptive_document_agent.agent.guided.slide_copy import detail
    page = next((p for p in report.pages if p.key == section.key), None)
    points = []
    for point in page.points if page else []:
        points.append(dict(label=point.label, kind=point.kind, references=point.references,
                           source_names=point.source_names))
        if supporting := detail(point.text):
            points[-1]["speaker_detail"] = supporting
    if section.kind == "cover":
        points.append(dict(label=section.title, references=report.identity.references))
    quotes = {key: vars(reading.passages[key]) for item in points for key in item["references"]}
    series = [dict(**rows[c.row].catalog(), **reading.exhibit_trace(rows[c.row]), label=c.label,
                   coordinates=[dict(id=o.id, table=o.table_id, row=o.row_id, column=o.column_id,
                                     raw=o.raw_value, scale=o.unit_scale, original_unit=o.raw_unit)
                                for o in rows[c.row].cells]) for c in page.rows] if page else []
    details = dict(question=section.question, points=points, evidence=quotes, series=series)
    if page and page.figure:
        from adaptive_document_agent.agent.guided.category_exhibit import resolve_figure
        block = resolve_figure(page.figure, reading)
        quotes.update({key: vars(reading.passages[key]) for key in block.references})
        details["figure"] = dict(selection=page.figure.model_dump(), source=block.trace(reading))
    return details


def render(presentation, result):
    from adaptive_document_agent.agent.guided.publication import require_approved
    require_approved(result)
    report = result.guided_report
    reading = Reading(result.document, report.scope, result.validation_warnings)
    rows = row_choices(result.document, result.observations)
    content = display_content(report, reading, rows)
    groups = [[s["label"] for s in item["grid"]["series"]]
              for item in content.values() if item.get("display") == "chart" and item.get("grid")]
    colors = deck_color_map([k for group in groups for k in group], groups=groups)
    clear_trace(result)
    for section, plan in zip(report.outline.sections, result.presentation_plan.slides, strict=True):
        with record_section(presentation, plan, result):
            item = content[section.key]
            if section.kind in {"cover", "sources"}:
                slide = presentation.slides.add_slide(presentation.slide_layouts[0 if section.kind == "cover" else 14])
            else:
                slide = _base_slide(presentation, item["title"], item["headline"], measured_copy=True)
            slide.name = "composed_" + section.key
            if section.kind == "cover":
                _cover(slide, item)
            elif section.kind == "sources":
                _directory(slide, item)
                slide.element.cSld.set("name", DATA_INDEX_TAG)
            else:
                _body(slide, item, colors)
            _box(slide, "footer", item.get("footer"), 1.32, 6.47, 10.1, .32, 10, MUTED, align="right")
            slide.notes_slide.notes_text_frame.text = json.dumps(
                _notes(section, report, reading, rows), ensure_ascii=False, separators=(",", ":"))
    _number_slides(presentation)
    # The original closing stripe is taller than the content-page stripe.
    from pptx.util import Inches
    for shape in presentation.slides[-1].shapes:
        if shape.has_text_frame and shape.text == str(len(presentation.slides)) and shape.left > Inches(11.5):
            shape.top = Inches(6.24)
    from .presentation_source_appendix import render_source_appendix
    render_source_appendix(presentation, result)
    result.presentation_slide_counts = slide_counts(presentation, result)


def verify_guided_export(deck, result):
    """Read the final native objects back, including notes and signed value caches."""
    if not result.guided_report:
        return
    report = result.guided_report
    reading = Reading(result.document, report.scope, result.validation_warnings)
    rows = row_choices(result.document, result.observations)
    content = display_content(report, reading, rows)
    if len(deck.slides) != len(content):
        raise ValueError("Exported research page count changed")
    for ordinal, (section, slide) in enumerate(zip(report.outline.sections, deck.slides), 1):
        data = content[section.key]
        for shape in slide.shapes:
            if shape.name.startswith(("composed:", "chart:source", "table:source")) and (
                    min(shape.left, shape.top) < 0 or shape.left + shape.width > deck.slide_width
                    or shape.top + shape.height > deck.slide_height):
                raise ValueError(f"Approved content outside the slide on {section.key}: {shape.name}")
        texts = Counter(s.text.replace("\v", "") for s in slide.shapes if s.has_text_frame and s.text.strip())
        expected = [data[k] for k in ("title", "headline", "subject", "dated", "footer", "method", "basis")
                    if data.get(k)]
        if not data.get("figure") and not data.get("pair"):
            expected += [v for p in data.get("points", []) for v in (p["label"], p["text"])]
        expected += [v for pair in data.get("directory", []) for v in pair]
        charts = [s.chart for s in slide.shapes if s.has_chart]
        tables = [s.table for s in slide.shapes if s.has_table]
        count = 2 if data.get("pair") else int(data.get("display") == "chart")
        if len(charts) != count or len(tables) != int(data.get("display") == "table"):
            raise ValueError("An approved exhibit is missing or duplicated")
        if data.get("pair"):
            from .paired_render import verify_pair
            expected += verify_pair(slide, data)
        elif data.get("figure"):
            from .category_pages import verify_category
            expected += verify_category(slide, data, charts[0])
        if not data.get("pair") and (grid := data.get("grid")):
            if grid["note"]:
                expected.append(grid["note"])
            if charts:
                expected.append(grid["unit"])
                native = charts[0]
                categories = [c.label for c in native.plots[0].categories]
                if (native.chart_type != NATIVE_KIND[planned_kind(data)]
                        or categories != grid["periods"] or len(native.series) != len(grid["series"])
                        or any(s.name != row["label"] or list(s.values) != row["values"]
                               for s, row in zip(native.series, grid["series"]))):
                    raise ValueError("The exported chart no longer matches its approved physical source rows")
                verify_workbook(native, grid)
            if tables:
                cells = [[c.text for c in row.cells] for row in tables[0].rows]
                if cells != [[grid["unit"], *grid["periods"]], *[[s["label"], *s["raw"]] for s in grid["series"]]]:
                    raise ValueError("The exported table no longer matches the original source cells")
        if section.kind != "cover":
            expected.append(str(ordinal))
        if Counter(expected) != texts:
            raise ValueError("Missing approved copy or unexpected text on " + section.key)
        raw = slide.notes_slide.notes_text_frame.text
        if section.kind == "cover":
            # The existing archive verifier separately checks this complete suffix.
            raw = raw.partition("\n\nSource evidence\n")[0]
        notes = json.loads(raw)
        trace = notes.pop("ADA_EXPORT_TRACE_V1", None)
        if not trace or trace["planned_slide_id"] != section.key or notes != _notes(section, report, reading, rows):
            raise ValueError("Missing or changed original source notes on " + section.key)
