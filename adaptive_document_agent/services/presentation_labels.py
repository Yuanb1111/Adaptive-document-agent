"""Keep source-defined measure scope visible without changing observations."""

import re

from adaptive_document_agent.document_model import display_metric_name
from adaptive_document_agent.models import Observation


_METADATA = {"table_context", "section", "period_basis", "column_role"}


def _contains(text: str, value: str) -> bool:
    normalize = lambda s: " ".join(re.findall(r"[^\W_]+", s.casefold()))
    return f" {normalize(value)} " in f" {normalize(text)} "


def scope_dimensions(observation: Observation) -> dict[str, str]:
    """Category dimensions are audience context; table/column metadata is not."""
    return {k: str(v).strip() for k, v in
            {**observation.dimensions, **observation.category_dimensions}.items()
            if k not in _METADATA and str(v).strip()}


def qualify_heading(title: str, observations: list[Observation], *, separator: str = ', ') -> str:
    """Append only qualifiers explicitly shared by every displayed observation."""
    if not observations:
        return title
    common = scope_dimensions(observations[0])
    for observation in observations[1:]:
        dimensions = scope_dimensions(observation)
        common = {k: v for k, v in common.items()
                  if dimensions.get(k, "").casefold() == v.casefold()}
    missing = list(dict.fromkeys(v for v in common.values() if not _contains(title, v)))
    return f"{title} ({separator.join(missing)})" if missing else title


def qualified_metric_name(observation: Observation) -> str:
    return period_measure_heading([observation])


def period_measure_heading(observations: list[Observation]) -> str:
    """Keep the source table's identity on an otherwise unqualified subtotal."""
    metric = display_metric_name(observations[0])
    heading = qualify_heading(metric, observations)
    return source_subtotal_heading(heading, metric, observations)


def source_subtotal_heading(heading, metric, observations):
    if not re.fullmatch(r'total(?: (?:non[- ]?)?current)?|sub[- ]?total', metric, re.I):
        return heading
    owners = {(o.effective_table_id, o.source_table) for o in observations}
    if len(owners) != 1 or any(display_metric_name(o) != metric for o in observations):
        return heading
    table, caption = owners.pop()
    if not table or not caption or any(o.dimensions.get('table_context') != caption for o in observations):
        return heading
    if len(caption) > 72 or not re.search(r'[^\W\d_]', caption) or _contains(heading, caption):
        return heading
    return f'{heading} ({caption})'


def table_row_heading(title, rows, source_rows, *, separator=', '):
    """Keep a physical section when duplicate metric rows in one table need it."""
    heading = qualify_heading(title, rows, separator=separator)
    owners = {(o.table_id, o.metric_original, o.dimensions.get('section')) for o in rows}
    if len(owners) != 1:
        return heading
    table, metric, section = owners.pop()
    if not table or not section or _contains(heading, section):
        return heading
    if any(o.table_id == table and o.metric_original == metric and
           o.dimensions.get('section') not in (None, '', section) for o in source_rows):
        return f'{heading} ({section})'
    return heading


def source_share_heading(title, observations, denominators):
    """Expand 'Total' only from an explicit caption of the very same table."""
    from .presentation_share_claims import reported_denominator

    scopes = {denominators.get(item.effective_table_id, '') for item in observations}
    if (not observations or len(scopes) != 1 or not next(iter(scopes))
            or any(reported_denominator(item) != 'total' for item in observations)):
        return title
    denominator = next(iter(scopes))
    return re.sub(r'(?i)(%\s*of\s*|share of\s*)total\b',
                  lambda m: m[1] + denominator, title)


def source_fact_caption(text, observations, denominators):
    """Scope only an exact leading metric label, never unrelated prose claims."""
    labels = {readable_chart_heading(qualified_metric_name(item)) for item in observations}
    if len(labels) != 1:
        return text
    label = next(iter(labels))
    if not text.startswith(label + ':'):
        return text
    return source_share_heading(label, observations, denominators) + text[len(label):]


def compact_section_heading(title: str) -> str:
    """Use the authored topic prefix, retaining its full scope elsewhere."""
    if ":" in title:
        return title.split(":", 1)[0].strip()
    return re.sub(r"(?i)\s+across reported (?:balance sheet )?dates$", "", title).strip()


def readable_chart_heading(title: str, *, composition: bool = False) -> str:
    """Keep chart captions tied to their measure without pipeline boilerplate."""
    from .language_qa import clean_display_copy

    label = clean_display_copy(title)
    label = re.sub(r"%\s*of\s*", "% of ", label, flags=re.I)
    label = re.sub(r"(?i)\s*(?:[-–—]\s*)?reported values(?=\s*(?:\(|$))", "", label).strip()
    if composition and re.fullmatch(r"(?i)(?:(?:%\s*of\s*total|share of total)(?:\s+composition)?|composition)", label):
        return "Category share of total"
    return label or "Reported measure"


def _composition_scope(chart, observations, totals):
    """Resolve only explicit component labels from a validated plotted matrix."""
    from .composition_data import composition_data
    from .source_row_composition import source_row_views, source_row_heading

    data = composition_data(chart, observations, totals)
    views = source_row_views(observations, chart.composition_table_id) if chart.composition_table_id else observations
    dimension = chart.series_dimension or chart.x_dimension
    aliases = {}
    for original, view in zip(observations, views):
        category = {**view.dimensions, **view.category_dimensions}[dimension]
        for label in (category, original.metric_original, display_metric_name(original), qualified_metric_name(original),
                      f'{display_metric_name(original)}: {category}'):
            aliases.setdefault(_composition_label_key(label), set()).add(category)
    # A shared metric such as "Responses" identifies the whole measure, not
    # one component. Only labels that identify exactly one part are mechanical.
    components = {label: next(iter(categories)) for label, categories in aliases.items()
                  if label and len(categories) == 1}
    heading = source_row_heading(chart.title, chart, observations)
    if not heading.strip() or _composition_inventory(heading, components, data.categories, single=True):
        measures = {view.metric_original for view in views}
        heading = next(iter(measures)) + " composition" if len(measures) == 1 else "Category composition"
    return readable_chart_heading(heading, composition=True), components, data.categories


def _composition_label_key(text: str) -> str:
    """Match display whitespace without making a semantic approximation."""
    return " ".join(re.sub(r"%\s*of\s*", "% of ", text, flags=re.I).casefold().split())


def _composition_inventory(text, components, categories, *, single=False):
    """An exact component or complete label list is not an analytical claim."""
    value = _composition_label_key(text)
    if single and value in components:
        return True
    if not value or not components:
        return False
    # Match full known labels first: category names may themselves contain
    # commas or "and", which must not be split into imagined components.
    labels = sorted(components, key=len, reverse=True)
    pattern = "(?:" + "|".join(re.escape(label) for label in labels) + ")"
    separator = r"\s*(?:,\s*(?:and\s+)?|;|\band\b|&)\s*"
    if not re.fullmatch(pattern + "(?:" + separator + pattern + ")+", value):
        return False
    found = {components[match.group()] for match in re.finditer(pattern, value)}
    return found == set(categories)


def composition_heading(title, chart, observations, totals=()):
    """Scope mechanical component captions to the complete composition.

    Authored takeaways are preserved verbatim. No denominator or subject is
    inferred from surrounding table prose; the chart's own title is preferred.
    """
    from .source_row_composition import source_row_heading
    title = source_row_heading(title, chart, observations)
    heading, components, categories = _composition_scope(chart, observations, totals)
    return heading if (_composition_inventory(title, components, categories, single=True)
                       or title.strip().casefold() in {'reported measure', 'reported measures'}) else title


def composition_message(message, chart, observations, totals=()):
    """Let the chart legend carry an exact repeated component inventory."""
    _, components, categories = _composition_scope(chart, observations, totals)
    if not _composition_inventory(message, components, categories):
        return message
    question = chart.question.strip()
    return "" if _composition_inventory(question, components, categories, single=True) else question
