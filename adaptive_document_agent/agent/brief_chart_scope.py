"""Keep chart horizons distinct from the additional evidence available to readers."""
import json


def plotted_periods(exhibits):
    """Index only printed periods of plotted rows, without interpolating gaps."""
    directory = {}
    for key, exhibit in exhibits.items():
        groups = {}
        for row in exhibit.get('rows', ()):
            if row.get('plotted') is not True or not row.get('measure') or not row.get('period'):
                continue
            basis = tuple(row.get(k) for k in ('measure', 'unit', 'currency', 'scale'))
            periods = groups.setdefault(basis, [])
            if row['period'] not in periods:
                periods.append(row['period'])
        if groups:
            directory[key] = [dict(measure=m, unit=u, currency=c, scale=s, periods=p)
                              for (m, u, c, s), p in groups.items()]
    return directory


def _same_chart(current, old):
    if current == old:
        return True
    # A literal reviewer note can be appended while the challenged display
    # stays verbatim. Keep the question open for the next independent review.
    if not isinstance(old, dict):
        return False
    original = old.get('qualifications')
    now = current.get('qualifications')
    return (isinstance(original, list) and isinstance(now, list) and now[:len(original)] == original
            and dict(current, qualifications=original) == old)


def chart_review_questions(result):
    """Pass questions about a chart to its own reviewer, never a saved verdict.

    Removing a link from a brief does not remove that chart from the deck.
    A joint objection belongs to the original set of charts, without guessing
    which one the reviewer meant or transferring it to a replacement slide.
    """
    from .linked_decision_brief import exhibit_directory
    from .brief_review_checkpoint import retry_checkpoints

    records = retry_checkpoints(result, limit=6)
    if not records:
        return []
    current = exhibit_directory(result)
    questions = []
    for warning in records:
        try:
            record = json.loads(warning.message)
            context = record['source_context']
            if context.get('chart_brief_contract') != 2 or record['pending'] or record['unavailable']:
                continue
            previous = context['linked_exhibits']
            for i, item in enumerate(record['candidate']['items']):
                links = item.get('analysis_slide_ids')
                issues = record['checked'].get(str(i))
                if (not isinstance(links, list) or not 1 <= len(links) <= 2
                        or not all(k in current and _same_chart(current[k], previous.get(k)) for k in links)
                        or not isinstance(issues, list) or len(issues) != 1
                        or not isinstance(issues[0], str) or not 0 < len(issues[0].strip()) <= 1000):
                    continue
                question = dict(slide_ids=links, question=issues[0])
                if question not in questions:
                    questions.append(question)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    # Several successive objections on one finding must not crowd out
    # the only objection to a different linked chart.
    latest = {tuple(q['slide_ids']): q for q in questions}
    return list(latest.values())[-6:]
