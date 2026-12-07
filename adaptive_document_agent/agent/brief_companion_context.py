"""Retrieve nearby source context without deciding its analytical importance."""
import re


def add_exhibit_evidence(excerpts, pages, slides, selection):
    """Supply the retained charts' literal qualifications alongside their numbers."""
    from adaptive_document_agent.services.source_quotes import normalize_quote
    from .retained_analysis import RetainedAnalysisSelection

    if not selection:
        return
    selected = RetainedAnalysisSelection.model_validate(selection)
    active = {iid: set(s.source_pages) for s in slides if s.slide_type == 'analysis'
              and s.chart_ids for iid in s.insight_ids}
    for decision in selected.decisions:
        if (decision.decision != 'include' or not decision.page
                or decision.insight_id not in selected.ordered_insight_ids
                or decision.insight_id not in active):
            continue
        for quote in decision.page.all_context_evidence:
            page, text = quote.page, quote.text
            if page not in active[decision.insight_id] or page not in pages:
                continue
            existing = excerpts.get(page, '')
            literal = normalize_quote(text)
            if not literal or literal in normalize_quote(existing):
                continue
            if text not in pages[page]:
                if literal not in normalize_quote(pages[page]):
                    raise ValueError('Retained exhibit qualification is not on its original page.')
                # A typography-only match does not identify raw offsets. Use
                # the actual PDF page, never model-normalized source text.
                excerpts[page] = pages[page]
            else:
                excerpts[page] = (existing + '\n[SEPARATE SOURCE PASSAGE]\n' if existing else '') + text


def companion_excerpts(result, selected, *, max_chars=24000, max_pages=6):
    """Keep literal nearby tables/narrative sharing selected source identities.

    A neighboring reconciliation, definition or alternative scenario is a
    reading candidate, not an automatically required metric or supported cause.
    Full source pages are preferred; bounded prefixes remain explicitly scoped
    by the briefing writer. No company/industry/metric vocabulary is imposed.
    """
    labels = {re.sub(r'\s+', ' ', o.metric_original).casefold().strip()
              for o in result.observations if any(e.page in selected for e in o.evidence)}
    labels = {label for label in labels if len(label) >= 3}
    if not labels:
        return {}
    neighbors = {p + step for p in selected for step in (-1, 1)} - selected.keys()
    candidates = []
    for page in result.document.pages:
        if page.page_number not in neighbors or not page.text.strip():
            continue
        normalized = re.sub(r'\s+', ' ', page.text).casefold()
        score = sum(label in normalized for label in labels)
        if score:
            candidates.append((score, page))
    output = {}
    for _, page in sorted(candidates, key=lambda item: (-item[0], item[1].page_number)):
        if len(output) >= max_pages or max_chars < 1200:
            break
        text = page.text[:min(9000, max_chars)]
        output[page.page_number] = text
        max_chars -= len(text)
    return output
