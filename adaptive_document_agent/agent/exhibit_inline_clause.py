"""Match a standalone clause locator to an exact, directly explained source sentence."""
import re

from adaptive_document_agent.services.relation_spans import keys, occurrences, original

from .exhibit_causality import _statements, require_fact_start
from .exhibit_comparison_cells import _corroborate, _display_name
from .exhibit_comparison_subject import _attribution, _rates
from .exhibit_link_coverage import verify_link_coverage
from .exhibit_periods import _column, mentions
from .exhibit_single import _LINK, original_series_table


def _space(text):
    return " ".join(text.split())


def inline_event(proof, excerpt, plan):
    """The period may terminate a locator only. Never alter the quotation or its punctuation."""
    body = plan.graph.event[:-1]
    if (not body or body != body.strip() or _space(excerpt.text) != _space(plan.evidence)
            or not excerpt.text.endswith(".") or re.search(r"\n\s*\n", excerpt.text)
            or excerpt not in _statements(proof)):
        raise ValueError("A clause locator needs the entire unmodified source sentence")
    spans = list(occurrences(proof.text, keys(body)))
    if len(spans) != 1:
        raise ValueError("A clause locator must have one original occurrence")
    hit = original(proof, spans[0])
    require_fact_start(proof, hit)
    if (hit.start != excerpt.start or hit.end >= excerpt.end or _space(hit.text) != _space(body)
            or len(mentions(hit)) < 2):
        raise ValueError("A clause locator must cover the complete dated opening")
    roots = [b for b in plan.graph.branches if not b.parent]
    suffix = _space(excerpt.text[len(hit.text):])
    if (not roots or any(b.role != "contributes" or b.link != roots[0].link for b in roots)
            or not _LINK.fullmatch(_space(roots[0].link))
            or not suffix.startswith(", " + _space(roots[0].link) + " ")):
        raise ValueError("The original comma must directly join this change to its cause")
    return hit


def check_inline_levels(causal, proof, levels, magnitude, observations, pages, *, details=None):
    """Prove the entire comparison again using the original dates, cells and rates."""
    event = causal.event
    dates = mentions(event)
    if (len(levels) < 2 or len(levels) != len(dates) or causal.subject.start != event.start
            or keys(event.text[:causal.marker.start-event.start]) != keys(causal.subject.text)
            or not all(d.closing and d.source == level.source_period and level.source_amount
                       and level.source_name == causal.subject for d, level in zip(dates, levels, strict=True))):
        raise ValueError("The complete named and dated path must own the clause")
    verify_link_coverage(causal, proof)
    if not details:
        _attribution(causal, proof)
    _rates(causal, levels, magnitude)
    first = observations[levels[0].observation]
    table = original_series_table(first, observations, pages)
    if not _display_name(keys(first.metric_original), keys(causal.subject.text)):
        raise ValueError("The direct quotation must retain the displayed measure")
    for level, date in zip(levels, dates, strict=True):
        row = observations[level.observation]
        if (row.row_id != first.row_id or row.entity != first.entity
                or row.category_dimensions != first.category_dimensions
                or row.raw_unit != first.raw_unit or magnitude and row.value >= 0):
            raise ValueError("The comparison must retain one physical row and sign")
        _column(row, date, pages)
        _corroborate(row, table, observations, pages)
