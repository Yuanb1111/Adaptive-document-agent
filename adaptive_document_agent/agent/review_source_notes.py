"""Publish independently requested counterevidence from a page's own original sources."""
import re

from pydantic import BaseModel, ConfigDict, Field

from adaptive_document_agent.services.source_amount_literal import source_amount_literal
from adaptive_document_agent.services.financial_formatter import normalize_currency_symbol


class ReviewCell(BaseModel):
    model_config = ConfigDict(extra='forbid')
    row_label: str = Field(min_length=1, max_length=160)
    period: str = Field(min_length=1, max_length=80)
    raw_value: str = Field(min_length=1, max_length=60)


class ReviewSourceNote(BaseModel):
    model_config = ConfigDict(extra='forbid')
    page: int = Field(ge=1)
    sentence: str = Field(min_length=12, max_length=1800,
        description='One complete verbatim source sentence. For table cells use the preceding sentence defining the table population.')
    cells: list[ReviewCell] = Field(default_factory=list, max_length=4)
    replaces: str | None = Field(default=None, min_length=12, max_length=720,
        description='When a visible source-attributed sentence is materially misleading, copy that complete sentence exactly to replace it with this original quotation. Otherwise null.')


def _original_sentence(page, sentence):
    text = ' '.join(sentence.split())
    if not re.fullmatch(r'.+[.!?]', text) or re.search(r'[.!?]\s+[A-Z]', text):
        raise ValueError('A source note needs one complete sentence.')
    starts = []
    for paragraph in re.split(r'\n\s*\n', page.text):
        paragraph = ' '.join(paragraph.split())
        starts.extend(m.start() for m in re.finditer(r'(?:^|(?<=[.!?]) )' + re.escape(text) + r'(?= |$)', paragraph))
    if len(starts) != 1:
        raise ValueError('The complete source sentence must occur once on its cited page.')
    return text


def _table_cells(note, page, result, sentence):
    tables = [t for t in page.tables if t.rows]
    scoped = [t for t in tables if sentence in ' '.join(' '.join(getattr(t,'raw_header_lines',[])).split())]
    if scoped:
        tables = scoped
    if len(tables) != 1:
        raise ValueError('A cited table note must identify one original table.')
    table, = tables
    tail = ' '.join(page.text.split()).partition(sentence)[2]
    first_label = table.rows[0].cells[0]
    prefix, found, _ = tail.partition(first_label) if first_label else ('', '', '')
    if not found or len(prefix) > 650 or re.search(r'[.!?]\s+[A-Z]', prefix):
        raise ValueError('A table note needs its own immediately preceding source definition.')
    selected = []
    for cell in note.cells:
        label = cell.row_label
        if any(label in line for line in getattr(table,'raw_body_lines',[])):
            label = re.sub(r'\(\d+\)$', '', label).rstrip()
        rows = [o for o in result.observations if o.table_id == table.table_id
                and o.metric_original == label and o.raw_value == cell.raw_value
                and o.validation_status == 'valid' and any(e.page == page.page_number
                    and e.table_id == table.table_id and e.text == cell.raw_value for e in o.evidence)
                and _same_period(o, cell.period, page)]
        if len(rows) != 1:
            raise ValueError('A review cell must identify one original observation.')
        o, = rows
        i, j = o.row_id, o.column_id
        if (i is None or j is None or not 0 <= i < len(table.rows) or not 0 < j < len(table.rows[i].cells)
                or table.rows[i].alignment_status != 'resolved' or table.rows[i].cells[0] != label
                or table.rows[i].cells[j] != cell.raw_value or j >= len(table.column_periods)
                or table.column_periods[j] != o.period or not _cell_literal(o, table, j)):
            raise ValueError('A review cell must bind to its original row, dated column and unit.')
        selected.append(o)
    if len({o.id for o in selected}) != len(selected):
        raise ValueError('Duplicate source cells in a review note.')
    return selected


def _same_period(observation, period, page):
    if observation.period == period:
        return True
    from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
    from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
    from adaptive_document_agent.validation.flow_date_notation import _column_closing
    match = re.fullmatch(r'(?:the )?(?:year|('+'|'.join(MONTH_COUNTS)+r'|1[0-2]|[1-9]) months?) ended (.+)', period, re.I)
    if not match or len(dates := literal_calendar_dates(match[2])) != 1:
        return False
    end, = dates
    duration = month_count(match[1].lower()) if match[1] else 'FY'
    label = ('FY' if duration == 'FY' else f'{duration}M') + end[:4]
    return observation.period == label and _column_closing(observation,duration,end[:4],{page.page_number:page},{}) == end


def _cell_literal(row, table, column):
    if (column < len(table.column_currencies) and column < len(table.column_scales)
            and normalize_currency_symbol(table.column_currencies[column]) == normalize_currency_symbol(row.currency)
            and table.column_scales[column] == row.unit_scale and (amount := source_amount_literal(row))):
        return amount
    if (row.unit == row.unit_family == 'days' and not row.currency and row.unit_scale == 1
            and re.search(r'\bdays\b',row.metric_original,re.I) and re.fullmatch(r'\d{1,12}(?:\.\d+)?',row.raw_value)
            and float(row.raw_value) == row.value):
        return row.raw_value + ' days'
    return None


def render_source_note(note, result, allowed_pages):
    if note.page not in allowed_pages:
        raise ValueError('A review note references a page outside this finding.')
    page = next(p for p in result.document.pages if p.page_number == note.page)
    sentence = _original_sentence(page, note.sentence)
    rows = _table_cells(note, page, result, sentence) if note.cells else []
    tables = {t.table_id:t for t in page.tables}
    facts = [f'{o.metric_original} ({cell.period}): {_cell_literal(o,tables[o.table_id],o.column_id)}.'
             for o,cell in zip(rows,note.cells,strict=True)]
    return ' '.join([f'The source states, “{sentence}”', *facts]), {o.id for o in rows}


def with_source_notes(parts, ids, notes, result, drivers, observations, *, bullet_rows=None):
    if not notes:
        return parts, ids
    pages = {q.page for driver in drivers for q in driver.proof_quotes}
    pages.update(e.page for o in observations for e in o.evidence)
    parts, ids = list(parts), set(ids)
    bindings = [[] for _ in parts]
    for raw in notes:
        note = ReviewSourceNote.model_validate(raw)
        text, cells = render_source_note(note, result, pages)
        if any(text in part for part in parts):
            raise ValueError('Duplicate source note on a finding.')
        if note.replaces:
            target = re.compile(r'(?:^|(?<=[.!?]) )' + re.escape(note.replaces) + r'(?= |$)')
            hits = [(i,m) for i,part in enumerate(parts) for m in target.finditer(part)]
            if len(hits) != 1 or not note.replaces.endswith(('.', '!', '?')):
                raise ValueError('The source correction must identify one complete displayed sentence.')
            i, match = hits[0]
            parts[i] = parts[i][:match.start()] + (' ' if match[0].startswith(' ') else '') + text + parts[i][match.end():]
        elif len(parts) >= 4:
            i = len(parts)-1
            parts[i] += ' ' + text
        else:
            i = len(parts)
            parts.append(text)
            bindings.append([])
        bindings[i] = sorted(set(bindings[i]) | cells)
        ids.update(cells)
    if bullet_rows is not None:
        bullet_rows.extend(bindings)
    if len(ids) > 40:
        raise ValueError('The cited source cells exceed the slide observation limit.')
    return parts, ids


def apply_review_notes(result, review):
    """Attach validated evidence to exact rejected findings, then require a new review."""
    import json
    from adaptive_document_agent.models import ValidationIssue
    from adaptive_document_agent.services.presentation_editorial import stamp_editorial_review
    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
    from .retained_analysis import SELECTION_CODE, selected_record, RetainedAnalysisSelection, selection_context, findings
    from .retained_page_sources import bound_authored_context, page_bindings
    from .chart_publication import bound_reader_copy
    proposed = {v.slide_id: [n for n in [v.source_note, *(v.additional_source_notes or [])] if n]
                for v in review.verdicts if not v.accepted and not v.assurance_changes
                and (v.source_note or v.additional_source_notes)}
    if not proposed:
        return False
    record = selected_record(result)
    if not record or not record.get('chart_interpretation'):
        return False
    bindings = bound_authored_context(result, result.presentation_plan)
    context = selection_context(result)
    selected = RetainedAnalysisSelection.model_validate(record['selection'])
    pages = {d.insight_id:d.page for d in selected.decisions if d.page}
    linked = findings(result, allow_new_copy=True)
    candidate = result.model_copy(deep=True)
    notes = dict(record.get('review_source_notes', {}))
    added = set()
    for slide in candidate.presentation_plan.slides:
        if slide.id not in proposed or slide.id not in bindings or len(slide.insight_ids) != 1:
            continue
        owner, = slide.insight_ids
        existing = list(notes.get(owner, []))
        page = pages[owner]
        insight, primary, _ = linked[owner]
        _, message, base_ids, parts = page_bindings(page,insight,primary,context,result,with_source_context=True)
        rows = [o for o in result.observations if o.id in base_ids]
        message, base, base_ids = bound_reader_copy(message,parts,page.source_context,rows,context['source_rows'],result)
        chosen = None
        for note in proposed[slide.id]:
            data = note.model_dump(exclude_none=True)
            if len(existing) >= 6 or data in existing:
                continue
            try:
                bullet_rows = []
                new_parts, ids = with_source_notes(base,base_ids,[*existing,data],result,
                    page.source_context,rows,bullet_rows=bullet_rows)
            except ValueError:
                continue
            chosen = new_parts, ids, bullet_rows
            existing.append(data)
        if chosen is None:
            continue
        new_parts, ids, bullet_rows = chosen
        position = 1 + len(bindings[slide.id].reported_paragraphs)
        bullets = [message,*new_parts,*slide.bullets[position:]]
        if len(bullets) > 5:
            continue
        slide.bullets = bullets
        slide.bullet_observation_ids = [sorted(base_ids),*bullet_rows,*slide.bullet_observation_ids[position:]]
        slide.observation_ids = sorted(ids)
        for theme in candidate.presentation_plan.themes:
            if theme.id == slide.theme_id:
                theme.observation_ids = sorted(set(theme.observation_ids) | ids)
        notes[owner] = existing
        added.add(slide.id)
    if not added:
        return False
    candidate.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, stage='presentation',
        severity='info', message=json.dumps({**record, 'review_source_notes':notes}, ensure_ascii=False)))
    PresentationPlanValidator().validate(candidate.presentation_plan, candidate)
    result.presentation_plan = stamp_editorial_review(candidate.presentation_plan, candidate, origin='repaired')
    result.validation_warnings = candidate.validation_warnings
    return added
