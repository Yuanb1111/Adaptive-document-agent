"""Detect explicit endpoint values borrowed from a differently named measure.

This is a conservative provenance check, not a semantic synonym engine. The
model owns labels and meaning; source-grounded aliases and qualified subjects
bind an explicit from/to amount. A number elsewhere on the slide is not evidence
for that measure.
"""

from decimal import Decimal, InvalidOperation
from functools import lru_cache
import re

from adaptive_document_agent.models import Observation, PresentationSlide
from .claim_validator import extract_metric_aliases
from .presentation_metric_binding import possessive_ratio_subject


_AMOUNT = re.compile(
    r"\b(?:from|to)\s+(?:(?:[A-Z]{3}|[$€£¥])\s*)?"
    r"(?P<number>[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
    r"\s*(?P<scale>thousand|million|billion|bn|[kmb])?(?!\w)", re.IGNORECASE)
_SCALES = {"": 1, "k": 1000, "thousand": 1000, "m": 1_000_000,
           "million": 1_000_000, "b": 1_000_000_000, "bn": 1_000_000_000,
           "billion": 1_000_000_000}


@lru_cache(maxsize=4096)
def _label_variants(original, canonical, presentation, categories, source_rows=()):
    """Reuse literal label parsing, never an observation or validation verdict."""
    aliases = set(extract_metric_aliases(original, canonical, presentation))
    for category in categories:
        aliases.update(f"{alias} for {category}" for alias in list(aliases))
        # Composition extraction keeps the parent measure as metric_original
        # and the literal source row as its category. That exact owned row is
        # also a subject; a similarly named row elsewhere is never an alias.
        if category.casefold() in {row.casefold() for row in source_rows}:
            aliases.add(category)
    variants = set()
    for label in aliases:
        if not label:
            continue
        label = " ".join(label.replace("_", " ").casefold().split())
        variants.add(label)
        for match in re.finditer(r"\b(\w+)/(\w+)\b", label):
            variants.update(label[:match.start()] + option + label[match.end():] for option in match.groups())
    # A source explicitly declaring A as a percentage/share of B owns A/B.
    # Keep this compound intact: its denominator must not own its endpoints.
    for source in (original, canonical, presentation):
        if not source:
            continue
        match = re.fullmatch(r"(.+?)\s*:?\s*(?:as\s+)?(?:%\s*of|share\s+of|percentage\s+of)\s+(.+)",
                             source.strip(), re.I)
        if match:
            numerator, denominator = (" ".join(part.strip(' :').casefold().split()) for part in match.groups())
            variants.update(numerator + separator + denominator for separator in ('/', ' / ', '/ ', ' /'))
    return tuple(sorted(variants))


@lru_cache(maxsize=4096)
def _label_pattern(label):
    return re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in label.split()) + r"(?!\w)", re.I)


def _number(value):
    try:
        return abs(Decimal(str(value).strip().replace(",", "").strip("()")))
    except InvalidOperation:
        return None


def scoped_value_errors(slide: PresentationSlide, observations: list[Observation],
                        label_catalog: list[Observation] | None = None, *,
                        result=None, plan=None, checked_context=None) -> list[str]:
    bullets = slide.bullets
    if slide.slide_type == "analysis" and result is not None and plan is not None:
        # A disclosure can have its own subject, units and dates. Use the same
        # reconstruction as direction validation. A quote marker alone or an
        # altered bullet never removes an endpoint from the analyst's claims.
        from adaptive_document_agent.agent.review_source_notes import direction_copy
        bullets = direction_copy(slide, plan, result, checked_context=checked_context)
    components = [slide.title, slide.message, *bullets]
    if not any(_AMOUNT.search(component) for component in components):
        return []  # This validator only checks explicit from/to endpoints.
    by_label: dict[str, list[Observation]] = {}
    selected_ids = {o.id for o in observations}
    for obs in label_catalog if label_catalog is not None else observations:
        # The key includes every source label and category. Different values,
        # periods and current selections still undergo the full check below.
        variants = _label_variants(obs.metric_original, obs.metric_canonical, obs.presentation_label,
                                   tuple(obs.category_dimensions.values()),
                                   tuple(sorted({e.row_label.strip() for e in obs.evidence
                                                 if e.row_label and e.row_label.strip()})))
        for variant in variants:
            # Table recovery can retain a parenthesized unit header as a row.
            # Its own unit metadata proves this literal token is a unit, not
            # a second measure that owns subsequent from/to amounts. Preserve
            # the observation; do not let this header steal a real subject.
            unit = ' '.join((obs.raw_unit or '').casefold().split())
            header = obs.metric_original.strip()
            if (unit and header.startswith('(') and header.endswith(')')
                    and ' '.join(header[1:-1].casefold().split()) == unit
                    and variant.strip('() ').casefold() == unit):
                continue
            group = by_label.setdefault(variant, [])
            if obs.id in selected_ids and obs not in group:
                group.append(obs)
    errors = []
    for component in components:
        # Preserve decimal points and split only definite statement boundaries.
        clauses = re.split(r";|\n|,?\s+\b(?:but|while|whereas)\b\s+|(?<=[.!?])\s+(?=[A-Z])", component)
        for clause_index, clause in enumerate(clauses):
            if not _AMOUNT.search(clause):
                continue
            matches = []
            for label in by_label:
                matches.extend((m.start(), m.end(), label) for m in _label_pattern(label).finditer(clause))
            selected = []
            for match in sorted(matches, key=lambda m: (-(m[1] - m[0]), m[0])):
                if not any(match[0] < old[1] and match[1] > old[0] for old in selected):
                    selected.append(match)
            selected.sort()
            if re.match(r"\s*its\s+(?:ratio|share)\b", clause, re.I):
                ratio_labels = {o.metric_original.casefold(): o.metric_original for o in observations}
                ratio = possessive_ratio_subject(clause, clauses[clause_index - 1] if clause_index else "", ratio_labels)
                if ratio is None:
                    if _AMOUNT.search(clause):
                        errors.append(f"slide {slide.id}: ratio endpoint subject is not uniquely supported by retained source rows.")
                    continue
                # Denominator mentions qualify the ratio, not its endpoints.
                selected = [(0, 0, ratio)]
            for idx, (_, end, label) in enumerate(selected):
                segment = clause[end:selected[idx + 1][0] if idx + 1 < len(selected) else len(clause)]
                named = by_label[label]
                for amount in _AMOUNT.finditer(segment):
                    scale = (amount.group("scale") or "").casefold()
                    number = _number(amount.group("number")) * _SCALES[scale]
                    def supports(obs):
                        # Explicit scale uses normalized values; otherwise also
                        # allow the exact source-unit display, never a guessed scale.
                        return number == _number(obs.value) or (not scale and number == _number(obs.raw_value))
                    if any(supports(o) for o in named):
                        continue
                    owners = [o for o in observations if supports(o) and o not in named]
                    if owners:
                        errors.append(f"slide {slide.id}: '{label}' uses endpoint {amount.group(0)!r} supported by another metric, not its own retained values. Preserve the metric definition and revise the claim.")
    return list(dict.fromkeys(errors))
