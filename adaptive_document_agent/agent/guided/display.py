"""Exact, reviewable reader copy shared by Markdown, PowerPoint and QA."""
from datetime import date
from itertools import groupby

from .reading import source_numbers
from .printed_markers import MarkerRow
from .rows import period_label, selected_rows


def ranges(pages):
    result = []
    for _, group in groupby(enumerate(sorted(set(pages))), key=lambda item: item[1] - item[0]):
        numbers = [n for _, n in group]
        result.append(str(numbers[0]) if len(numbers) == 1 else f"{numbers[0]}–{numbers[-1]}")
    return "、".join(result)


def _grid(page, rows, reading):
    if not page.rows:
        return {}
    chosen = selected_rows(page, rows)
    first = next(row for row in chosen if not isinstance(row, MarkerRow))
    header = reading.headers.get((first.page, first.source))
    periods = [period_label(o, header.dates.get(o.period) if header else None)
               + ("*" if o.audited_status == "unaudited" else "") for o in first.cells]
    notes = []
    if any(o.audited_status == "unaudited" for o in first.cells):
        notes.append("* 未经审计")
    if any(o.audited_status == "unknown" for o in first.cells):
        notes.append("未标注列不推定审计状态")
    if not first.chartable:
        notes.append("全年与中期分开比较")
    if len(chosen) > 1 and any(isinstance(row, MarkerRow) for row in chosen):
        notes.append("横杠沿用原表，不按零值计算")
    if header:
        for cell in first.cells:
            if not (end := header.dates.get(cell.period)):
                continue
            day = date.fromisoformat(end)
            closing = f"{day.month}月{day.day}日"
            if cell.period.startswith("FY") and not end.endswith("-12-31"):
                note = f"财年截至{closing}"
            elif cell.period.startswith("6M") and not end.endswith("-06-30"):
                note = f"中期为截至{closing}止六个月"
            elif "M" in cell.period and not cell.period.startswith("6M"):
                note = f"{period_label(cell, end).split('年')[-1]}截至{closing}"
            else:
                continue
            if note not in notes:
                notes.append(note)
    return dict(unit=first.unit, periods=periods, note="。".join(notes),
                series=[dict(label=choice.label, raw=[c.raw_value for c in row.cells],
                             values=row.values()) for choice, row in zip(page.rows, chosen)])


def page_content(section, page, reading, rows):
    """Visible evidence copy shared by the author, independent readers and exporter."""
    return dict(title=section.title, headline=page.headline, display=page.display,
                points=[dict(label=item.label, text=item.text) for item in page.points],
                grid=_grid(page, rows, reading))


def display_content(report, reading, rows):
    outline = report.outline
    identity = report.identity
    pages = {p.key: p for p in report.pages}
    sources = []
    output = {}
    for section in outline.sections:
        key = section.key
        if section.kind == "sources":
            output[key] = dict(title=section.title, directory=sources,
                method="页码按原 PDF 的文件顺序计算。每页备注保留对应引文及所用表格的原始值。",
                basis="金额沿用原表币种和单位。括号表示负数。期末余额与期间流量分列，管理层预计不视为已实现结果。")
            continue
        if section.kind == "cover":
            cited = sorted({reading.passages[k].page for k in identity.references})
            data = dict(title=outline.name, subject=identity.subject, dated=identity.dated)
        else:
            page = pages[key]
            cited = source_numbers(page, reading, rows)
            data = page_content(section, page, reading, rows)
        data["footer"] = "来源　PDF 第 " + ranges(cited) + " 页"
        sources.append([section.title, ranges(cited)])
        output[key] = data
    return output


def visible_strings(content):
    """Inventory generated from approved fields, never from a potentially edited deck."""
    from adaptive_document_agent.services.guided_typography import balance, exhibit_layout, exhibit_note, point_copy
    for item in content.values():
        for key in ("title", "subject", "dated", "headline", "footer", "method", "basis"):
            if item.get(key):
                yield item[key]
        if item.get("subject"):
            yield balance(item["subject"], 6.68, 36)
        grid = item.get("grid")
        layout = exhibit_layout([p["text"] for p in item["points"]], item["display"]) if grid else None
        for index, point in enumerate(item.get("points", [])):
            yield point["label"]
            yield point["text"]
            yield point_copy(point["text"], bool(grid), width=layout.width_for(index) if layout else None)
        for title, numbers in item.get("directory", []):
            yield title
            yield numbers
        if grid:
            yield grid["unit"]
            yield from grid["periods"]
            if grid["note"]:
                yield grid["note"]
                yield exhibit_note(grid["note"], 6.8 - layout.extra)
            for row in grid["series"]:
                yield row["label"]
                yield from row["raw"]


def markdown(content):
    parts = []
    for item in content.values():
        parts.append("## " + item["title"])
        for key in ("subject", "dated", "headline", "method", "basis"):
            if item.get(key):
                parts.append(item[key])
        for point in item.get("points", []):
            parts.append(f"**{point['label']}**　{point['text']}")
        grid = item.get("grid")
        if grid:
            lines = [" | ".join([grid["unit"], *grid["periods"]]),
                     " | ".join(["---"] * (len(grid["periods"]) + 1))]
            lines += [" | ".join([r["label"], *r["raw"]]) for r in grid["series"]]
            parts.append("\n".join(lines))
            if grid["note"]:
                parts.append(grid["note"])
        for title, numbers in item.get("directory", []):
            parts.append(f"{title}　PDF 第 {numbers} 页")
        if item.get("footer"):
            parts.append(item["footer"])
    return "\n\n".join(parts)
