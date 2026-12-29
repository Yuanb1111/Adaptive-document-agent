"""Carry a plotted row's own printed period header onto its evidence link."""
import re

from adaptive_document_agent.models.executive_brief import LINKED_EVIDENCE_LIMIT


_PERIOD = re.compile(r'(?<!\w)(?:FY|(?:1[0-2]|[1-9])M)(?:19|20)\d{2}(?!\w)', re.I)


def _flat(text):
    return ' '.join(text.split())


def _header_ref(obs, page, blocks, selected):
    """Require one literal complete row and one unique, contiguous header on that page."""
    tables = [t for t in page.tables if t.table_id == obs.table_id]
    if len(tables) != 1:
        return None
    table = tables[0]
    columns = [i for i, period in enumerate(table.column_periods) if period == obs.period]
    rows = [row for row in table.rows if row.cells and row.cells[0] == obs.metric_original
            and any(i < len(row.cells) and row.cells[i] == obs.raw_value for i in columns)]
    if len(rows) != 1 or not table.raw_header_lines:
        return None
    row = _flat(' '.join(cell or '' for cell in rows[0].cells))
    header = _flat(' '.join(table.raw_header_lines))
    original = _flat(page.text)
    if (not row or not header or original.count(row) != 1 or original.count(header) != 1
            or original.index(header) >= original.index(row)
            or not re.search(r'(?<!\d)' + obs.period[-4:] + r'(?!\d)', header)):
        return None
    local = {k: _flat(b['text']) for k, b in blocks.items() if b['page'] == page.page_number}
    if not any(row in local.get(k, '') for k in selected):
        return None
    refs = [k for k, text in local.items() if header in text and text in original]
    return refs[0] if len(refs) == 1 else None


def with_plotted_period_headers(point, blocks, result):
    """Add only a missing physical header. The normal numeric and meaning reviews still apply."""
    refs = list(dict.fromkeys(point.source_block_ids))
    periods = set(_PERIOD.findall(' '.join([point.heading, point.judgment, point.source_detail]).upper()))
    plan = getattr(result, 'presentation_plan', None)
    if not periods or not plan or any(k not in blocks for k in refs):
        return point
    charts = {key for slide in plan.slides if slide.id in point.exhibit_ids for key in slide.chart_ids}
    plotted = {key for chart in result.charts if chart.id in charts for key in chart.observation_ids}
    pages = {p.page_number:p for p in result.document.pages}
    additions = []
    missing = False
    for period in sorted(periods):
        matches = set()
        for obs in result.observations:
            if obs.id not in plotted or obs.period != period or not obs.table_id:
                continue
            for quote in obs.evidence:
                if quote.page in pages and quote.table_id == obs.table_id and quote.text == obs.raw_value:
                    ref = _header_ref(obs, pages[quote.page], blocks, refs)
                    if ref:
                        matches.add(ref)
        if not matches:
            missing = True
            continue
        if len(matches) != 1:
            return point
        additions.extend(matches)
    if missing:
        from .brief_plotted_headers import shared_row_header
        shared = shared_row_header(result, plotted, periods, blocks, refs)
        if not shared or not set(additions) <= {shared}:
            return point
        additions = [shared]
    combined = list(dict.fromkeys([*refs, *additions]))
    if len(combined) == len(refs) or len(combined) > LINKED_EVIDENCE_LIMIT:
        return point
    return point.model_copy(update={'source_block_ids': combined})
