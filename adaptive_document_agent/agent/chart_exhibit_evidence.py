"""Freeze the displayed evidence before writing, including secondary series."""
from dataclasses import dataclass

from .chart_series_context import companion_directions, interim_comparison, selected_rate
from .exhibit_restatements import bind_display_copy


@dataclass(frozen=True)
class DisplayEvidence:
    companion_ids: tuple[str, ...]
    comparison: str
    rate: str

    def bind(self, page, rows, facts=None):
        if facts:
            declared = facts.declaration
            expected = declared.qualification.text if declared else facts.limitation.text
            original = declared.judgment.text if declared else facts.decision.text
            if (declared != page.declaration or page.judgment != original
                    or (declared and (facts.decision.text != declared.judgment.projected().text
                                      or facts.limitation.text != declared.qualification.projected().text))
                    or page.qualification != expected or (declared and page.passages != declared.passages)):
                raise ValueError('The displayed fields do not own this declaration')
        qualification = facts.limitation.text if facts else page.qualification
        judgment = facts.decision.text if facts else page.judgment
        return bind_display_copy({'judgment': judgment, 'qualification': qualification},
                                 rows, self.comparison, self.rate,
                                 narrative=facts.bound_decision if facts else None)


def annual_directions(result, primary, chart):
    """Reproduce the movement between consecutive points on a short plotted series."""
    import re
    if (chart is None or not 2 <= len(primary) <= 3
            or set(getattr(chart, 'observation_ids', ())) != primary):
        return ''
    rows = [o for o in result.observations if o.id in primary]
    if (len(rows) != len(primary) or any(not re.fullmatch(r'FY\d{4}', o.period or '')
            or o.value is None or o.validation_status != 'valid' for o in rows)):
        return ''
    rows.sort(key=lambda o: o.period)
    captions = []
    for first, last in zip(rows, rows[1:]):
        pair = companion_directions(result, [first.id, last.id])
        if len(pair) != 1:
            return ''
        captions.extend(pair)
    return ' '.join(captions)


def display_evidence(result, finding, source_rows, *, chart=None):
    primary = set(finding['observation_ids'])
    companions, comparison = interim_comparison(result, primary, source_rows)
    insight = next(i for i in result.insights if i.id == finding['insight']['id'])
    rate = selected_rate(result, insight, primary)
    if comparison and not rate and (annual := annual_directions(result, primary, chart)):
        # A same-row interim comparison is supporting evidence. The plotted
        # series comes first, with each direction tied to its own endpoints.
        comparison = annual + ' ' + comparison
    return DisplayEvidence(tuple(companions), comparison, rate[1] if rate else '')


def writing_packet(packet, order, reasons, reading_pages, previous_review):
    """Drop unselected proposals, never remote proof or contrary evidence.

    Reading pages are hints, not a boundary on material disclosures.
    """
    selected = {ref: packet['findings'][ref] for ref in order}
    profile = packet['profile']
    # The section inventory has already been read at selection time. Keep the
    # overview, limitations, requirements and any independent objections.
    profile = {key: value for key, value in profile.items() if key != 'important_sections'}
    return dict(packet, profile=profile, findings=selected, selected=order,
                reasons={ref: reasons[ref] for ref in order},
                related_reading_pages={ref: reading_pages.get(ref, []) for ref in order},
                previous_review=previous_review)
