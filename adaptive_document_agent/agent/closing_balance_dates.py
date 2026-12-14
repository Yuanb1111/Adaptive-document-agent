"""Bind interim closing-balance captions to explicit, quoted period definitions."""
import json
import re

from adaptive_document_agent.extraction.period_header_geometry import MONTH_COUNTS, month_count
from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.models.executive_brief import BriefQuote
from adaptive_document_agent.services.calendar_claims import literal_calendar_dates
from .retained_analysis import (
    SELECTION_CODE, RetainedAnalysisSelection, _validate_selection, fingerprint,
    selected_record, selection_context,
)
from .retained_page_sources import validate_authored_pages
from .review_located_pages import keep_used_review_pages


_DEFINITION = re.compile(
    r'["“](?P<period>(?P<count>1[0-2]|[1-9])M(?P<year>(?:19|20)\d{2}))["”]\s+'
    r'(?:the )?(?P<duration>' + '|'.join(MONTH_COUNTS) + r'|1[0-2]|[1-9]) months? ended '
    r'(?P<date>[A-Za-z]+ \d{1,2}, (?:19|20)\d{2})\.?', re.I)


def defined_closings(pages, periods):
    """Do not infer a calendar endpoint from a fiscal year or month count."""
    matches = {}
    for page in pages:
        for line in page.text.splitlines():
            match = _DEFINITION.fullmatch(' '.join(line.split()))
            if not match or match['period'] not in periods:
                continue
            dates = literal_calendar_dates(match['date'])
            if (match['period'] in matches or len(dates) != 1
                    or match['year'] != match['date'][-4:]
                    or month_count(match['duration']) != int(match['count'])):
                return {}
            matches[match['period']] = (next(iter(dates)), BriefQuote(page=page.page_number, text=match[0]))
    return matches if matches.keys() == periods else {}


def definition_quotes(pages, definitions):
    """Consecutive dictionary entries form a single verifiable source passage."""
    original = {p.page_number: ' '.join(p.text.split()) for p in pages
                if p.page_number in {q.page for _, q in definitions.values()}}
    quotes = []
    for _, quote in definitions.values():
        if quotes and quotes[-1].page == quote.page:
            joined = quotes[-1].text + ' ' + quote.text
            if len(joined) <= 1800 and joined in original[quote.page]:
                quotes[-1] = BriefQuote(page=quote.page, text=joined)
                continue
        quotes.append(quote)
    return quotes


def repair_closing_dates(result, slide, reason):
    """Only project an exact reviewer-identified closing row. Preserve every amount."""
    if not re.search(r'\bas[ -]of\b', reason, re.I) or len(slide.insight_ids) != 1:
        return False
    owner, = slide.insight_ids
    record = selected_record(result)
    selection = RetainedAnalysisSelection.model_validate(record['selection'])
    page = next(d.page for d in selection.decisions if d.insight_id == owner)
    if (not page or not page.companion_ids or page.message != slide.message
            or not slide.bullets or slide.bullets[0] != slide.message):
        return False
    rows = [o for o in result.observations if o.id in page.companion_ids]
    periods = {o.period for o in rows}
    if (len(rows) != len(page.companion_ids) or len(periods) != len(rows)
            or len({(o.table_id, o.row_id, o.metric_original) for o in rows}) != 1):
        return False
    metric = rows[0].metric_original
    if not re.search(r'\bat (?:the )?end of\b|\bclosing balance\b', metric, re.I):
        return False
    prefix, sep, amounts = slide.message.rpartition(metric + ' — ')
    if not sep or not amounts.endswith('.') or sep + amounts[:-1] not in reason:
        return False
    definitions = defined_closings(result.document.pages, periods)
    if not definitions:
        return False
    context = selection_context(result)
    literals = {r['id']: r.get('amount_literal') for r in context['source_rows']}
    replacements = {}
    for row in rows:
        day, _ = definitions[row.period]
        literal = literals.get(row.id)
        if (not literal or any(d and d != day for d in (row.as_of_date, row.period_end))
                or not any(e.table_id == row.table_id and e.text == row.raw_value and e.row_label == metric
                           and row.period in (e.column_label or '').split() for e in row.evidence)):
            return False
        status = f' ({row.audited_status})' if row.audited_status in {'audited','unaudited'} else ''
        replacements[f'{row.period}{status}: {literal}'] = f'{literal}{status} as of {day}'
    for quote in definition_quotes(result.document.pages, definitions):
        if quote not in page.context_evidence:
            page.context_evidence.append(quote)
    parts = amounts[:-1].split('; ')
    if len(parts) != len(replacements) or set(parts) != replacements.keys():
        return False
    page.message = prefix + sep + '; '.join(replacements[part] for part in parts) + '.'
    located = {quote.page for _, quote in definitions.values()}
    keep_used_review_pages(result, context, record, {owner:page}, {owner:located})
    selection = RetainedAnalysisSelection.model_validate(selection.model_dump())
    _validate_selection(selection, context)
    validate_authored_pages(selection, context, result)
    updated = {**record, 'input_fingerprint': fingerprint(context),
               'selection': selection.model_dump(mode='json', exclude_none=True)}
    result.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, stage='presentation',
        severity='info', message=json.dumps(updated, ensure_ascii=False)))
    slide.source_pages = sorted(set(slide.source_pages) | located)
    for theme in result.presentation_plan.themes:
        if theme.id == slide.theme_id:
            if theme.rationale == slide.message:
                theme.rationale = page.message
            theme.source_pages = sorted(set(theme.source_pages) | located)
    slide.message = slide.bullets[0] = page.message
    return True
