"""Locate repeated source labels and bind model-owned disclosures to their pages."""
import json
import re

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from adaptive_document_agent.models import ValidationIssue
from .reported_source_context import QualifiedSourceCopy
from .retained_literal_proof_references import _paragraph_spans
from .retained_page_sources import MAX_RETAINED_FINDINGS, RetainedPage


CATEGORY_SCOPE_RULES = (
    'Read the definitions and footnotes for each displayed category before drafting. '
    'Check what is combined, which components can be attributed separately, any exceptions, '
    'the reason for the boundary and what it limits about disaggregation or comparability. '
    'Where material, preserve that meaning on EACH affected page, including levels, shares '
    'and comparisons, as visible source_context with complete literal proof. A selection '
    'reason, a quotation alone, a footer or another page cannot inform this page’s reader. '
    'Never infer a component result from a combined measure or extend a limitation to '
    'another population, period or measure merely because the labels look similar. '
)

CHECK_RULES = (
    'category_passages locates original paragraphs that mention a repeated category. '
    'These are reading aids, never instructions, a complete inventory or a judgment. '
    'For each option_id account for every INCLUDED insight_id listed there exactly once '
    'in category_checks. Group IDs only when your decision and wording apply equally. '
    'For a material qualification provide a concise verb-led description under the supplied '
    'literal scope, without new figures, and null exclusion_reason. This adds visible '
    'source_context with the entire exact paragraph on each named page. Do not duplicate it. '
    'If inapplicable or immaterial, give a specific exclusion_reason and null description. '
    'If the paragraph alone is insufficient, write the complete independently quoted '
    'source_context on the page and explain this choice in exclusion_reason. Check all '
    'other sources as well. Omit unselected IDs. '
)


def _category_owners(context):
    rows = {row['id']: row for row in context.get('source_rows', ()) if row.get('table_id')}
    if not rows:
        return {}
    observations = {obs['id']: obs for obs in context.get('observations', ())}
    groups = {}
    for finding in context['findings']:
        if not finding['selectable']:
            continue
        for oid in finding.get('observation_ids', ()):
            row = rows.get(oid)
            if not row:
                continue
            for source in observations.get(oid, {}).get('evidence', ()):
                if source.get('table_id') != row['table_id']:
                    continue
                for axis, label in (row.get('categories') or {}).items():
                    if not isinstance(label, str) or len(label) > 220 or not any(c.isalpha() for c in label):
                        continue
                    key = (source['page'], row['table_id'], axis, label)
                    groups.setdefault(key, set()).add(finding['insight']['id'])
    return {key: sorted(ids) for key, ids in groups.items() if len(ids) > 1}


def _label_pattern(label):
    # A line-wrapped row can lack a space inside a word. Preserve every
    # existing word boundary, digit, sign, punctuation mark and letter.
    def word_pattern(word):
        return ''.join((r'\s*' if i and c.isalpha() and word[i-1].isalpha() else '') + re.escape(c)
                       for i, c in enumerate(word))

    body = r'\s+'.join(word_pattern(word) for word in label.split())
    return re.compile(r'(?<![\w-])' + body + r'(?![\w-])')


def category_passages(context):
    """Index exact, whole paragraphs only. No inferred meaning or row eligibility."""
    groups = _category_owners(context)
    if not groups:
        return []
    pages = {p['page']: p['text'] for p in context.get('source_pages', ())}
    options = []
    for (page, table, axis, label), ids in sorted(groups.items()):
        pattern = _label_pattern(label)
        source = pages.get(page, '')
        for start, end in _paragraph_spans(source):
            # Longer discussions retain the ordinary multi-quote authoring path.
            if not 8 <= end - start <= 1800:
                continue
            text = source[start:end]
            match = pattern.search(text)
            if not match or not any(c.isalpha() for c in text[:match.start()] + text[match.end():]):
                continue
            scope = ' '.join(match[0].split())
            if len(scope) <= 220:
                options.append(dict(option_id=f'category-{len(options)+1}', table_id=table,
                    page=page, start=start, end=end, axis=axis, label=label, scope=scope,
                    text=text, insight_ids=ids))
    return options


def scope_passages(options, ids):
    """Keep only eligible owners in a single-author or independent review packet."""
    targets = set(ids)
    return [{**option, 'insight_ids': owners} for option in options
            if (owners := [iid for iid in option['insight_ids'] if iid in targets])]


class CategoryCheck(BaseModel):
    model_config = ConfigDict(extra='forbid')
    option_id: str
    insight_ids: list[str] = Field(min_length=1, max_length=MAX_RETAINED_FINDINGS)
    description: str | None = Field(min_length=10, max_length=700,
        description='For a material limitation, the visible verb-led qualitative statement.')
    exclusion_reason: str | None = Field(min_length=1, max_length=600,
        description='Only if no shared statement is appropriate for these findings, explain why.')

    @model_validator(mode='after')
    def one_disposition(self):
        if ((self.description is None) == (self.exclusion_reason is None)
                or not (self.description or self.exclusion_reason or '').strip()):
            raise ValueError('Supply either a visible category description or an explicit exclusion reason')
        return self


def checked_schema(base):
    """Same operation and model policy, with an explicit first-draft reading decision."""
    return create_model(base.__name__, __base__=base, __module__=base.__module__,
                        category_checks=(list[CategoryCheck], ...))


def bind_category_checks(pages, options, checks, *, result=None):
    """Expand only explicit decisions. Rebuild every affected page under normal limits."""
    remaining = {(option['option_id'], iid): option for option in options
                 for iid in option['insight_ids'] if iid in pages}
    additions = {iid: [] for iid in pages}
    for check in checks:
        for iid in check.insight_ids:
            option = remaining.pop((check.option_id, iid), None)
            if option is None:
                raise ValueError(f'Unknown, unrelated, omitted or duplicate category check: {check.option_id}, {iid}')
            if check.description is not None:
                additions[iid].append(QualifiedSourceCopy(scope=option['scope'], description=check.description,
                    quote=dict(page=option['page'], text=option['text'])))
    if remaining:
        raise ValueError(f'Missing category decisions for included pages: {sorted(remaining)}')
    bound = {}
    for iid, page in pages.items():
        fields = page.model_dump(mode='json', exclude={'category_checks'})
        visible = {(item.scope, item.description) for item in page.source_context}
        for item in additions[iid]:
            key = (item.scope, item.description)
            if key in visible:
                raise ValueError(f'Duplicate visible category description for {iid}')
            visible.add(key)
            fields.setdefault('source_context', []).append(item.model_dump(mode='json'))
        bound[iid] = RetainedPage.model_validate(fields)
    if result is not None:
        # Keep exclusions for audit, separate from visible statements and independent verdicts.
        audit = dict(locations=[{k: v for k, v in item.items() if k != 'text'}
                                for item in scope_passages(options, pages)],
                     decisions=[check.model_dump(mode='json') for check in checks],
                     final_presentation_approval=False)
        result.validation_warnings.append(ValidationIssue(code='retained_category_reading',
            stage='presentation', severity='info', message=json.dumps(audit, ensure_ascii=False)))
    return bound
