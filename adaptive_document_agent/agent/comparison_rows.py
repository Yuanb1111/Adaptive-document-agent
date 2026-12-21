"""Connect a prospective test to its displayed measure without making it a past trend."""
from dataclasses import replace

from adaptive_document_agent.services.relation_spans import keys, original
from adaptive_document_agent.document_model.series import period_sort_key, canonical_series_partition_key

from .change_evidence import _amount, _cut
from .operating_evidence import _sentences


def _matching_levels(decision, rows):
    """A source alias must be tied to the row independently of word similarity."""
    from adaptive_document_agent.services.executive_brief import _MONEY_QUANTITY
    edge = decision.comparison
    proof = decision.evidence[decision.passage_ids.index(edge.passage)]
    sentence, = (original(proof, s) for s in _sentences(proof.text)
                 if s.start <= edge.source_name.start-proof.start < s.end)
    matches = []
    for m in _MONEY_QUANTITY.finditer(sentence.text, edge.source_name.end-sentence.start):
        level = _cut(sentence, *m.span())
        candidates = []
        for row in rows:
            try:
                if _amount(level, row, magnitude=True):
                    candidates.append(row)
            except ValueError:
                continue
        if len(candidates) == 1:
            matches.append(candidates[0])
    # A single rounded number or repeated copy of the same number is insufficient.
    if len({r.value for r in matches}) < 2 or len({r.period for r in matches}) != len(matches):
        raise ValueError("The source alias does not establish this displayed series and reporting basis")
    return matches


def bind_comparison_rows(decision, observations, ids):
    edge = decision.comparison
    if not edge:
        return decision
    if observations is None:
        raise ValueError("A decision comparison requires displayed observations")
    rows = [observations[i] for i in ids if i in observations
            and keys(observations[i].metric_original) == keys(edge.display_subject)]
    unit = keys(edge.tested_period.text)[1:]
    if "year" in unit or "annual" in unit:
        rows = [r for r in rows if r.period_basis == "FY"]
    if not rows:
        raise ValueError("Comparison subject or period basis is not displayed")
    if keys(edge.display_subject) != keys(edge.tested.text):
        rows = _matching_levels(decision, rows)
    if (len({canonical_series_partition_key(r) for r in rows}) != 1
            or len({r.period for r in rows}) != len(rows)):
        raise ValueError("A comparison cannot merge different displayed series")
    ids = tuple(r.id for r in sorted(rows, key=lambda r: period_sort_key(r.period)))
    return replace(decision, rows=ids)
