"""Validate the model's source roles before any reader wording exists."""
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from pydantic import Field

from adaptive_document_agent.services.claim_facts import (
    ActivityBinding, AttributionProof, ChangeEndpoint, ChangeEvidence, ComparisonSubject, Mention, Reference, ReportedPeriod,
    DetailComparison, OffsetContext, SeriesInterval, SingleChange,
)
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.services.relation_spans import keys, occurrences, original, words

from .change_evidence import _amount, _cut, _endpoints
from .change_series import _series_rows
from .exhibit_adjoining import adjoining_interval
from .exhibit_breakdown import verify_breakdown
from .exhibit_causality import (
    RECOVERY_VERBS, CausalEvidence, GraphDeclaration, Movement, QuotedMovement, check_visible_link, locate, resolve_cause,
)
from .exhibit_changes import _rows
from .exhibit_continuation import repeated_metric
from .exhibit_graph_copy import BranchPhrase, archived_reason, project_phrases
from .exhibit_level_evidence import (
    bind_single_level, check_level_window, checked_level, dimensionless_pair, dimensionless_subject, printed_levels,
)
from .exhibit_periods import bind_activity, bind_single_period, comparison_periods, mentions
from .exhibit_series import check_alias, check_direction, series_interval
from .exhibit_signed_amount import verify_signed_amount
from .exhibit_single import verify_single_disclosure
from .exhibit_spans import cited_span
from .operating_evidence import _literal, _sentences


class CauseOpening(StrictStructuredOutput):
    form: Literal["statement", "nominal", "named", "series", "reference", "plural_reference", "synonym"]
    link: Literal["due to", "through", "as", "with", "from", "to"]
    emphasis: Literal["", "primarily", "mainly"]


class CauseCopy(CauseOpening):
    reason: str = Field(min_length=1, max_length=580)


class GraphCopy(CauseOpening):
    phrases: list[BranchPhrase] = Field(min_length=1, max_length=32)

    def projected(self, plan):
        return CauseCopy(**self.model_dump(exclude={"phrases"}),
                         reason=project_phrases(plan.graph, self.phrases, plan.anchor))


class NamedGraphCopy(GraphCopy):
    """Keep the source noun visible whenever it differs from the displayed label."""
    form: Literal["statement", "nominal", "named", "series"]


def forms(subject, direction):
    """Voice is a writing decision. The subject and the sign are fixed by the plan."""
    up = direction == "increase"
    verb = "increased" if up else "decreased"
    article = "an" if up else "a"
    synonym = "rise" if up else "reduction"
    named = f"{direction} in {subject}"
    return {
        "statement": ("reports that ", f"{subject} {verb}", ("due to", "through", "as", "with")),
        "nominal": (f"reports {article} ", named, ("from", "due to")),
        "named": ("attributes ", f"the {named}", ("to",)),
        "series": ("attributes ", f"{direction}s in {subject}", ("to",)),
        "reference": ("attributes ", f"the {direction}", ("to",)),
        "plural_reference": ("attributes ", f"the {direction}s", ("to",)),
        "synonym": ("attributes ", f"the {synonym}", ("to",)),
    }


def _levels(causal, name, rows, magnitude, coordinates, observations, pages, direction, proof, *, details=None):
    """Bind inline amounts. A separate reported list must pass through series_interval."""
    effect, marker, subject = causal.event, causal.marker, causal.subject
    periods = comparison_periods(effect, rows, pages)
    amounts = printed_levels(effect, [period.source for period in periods])
    parts = list(_sentences(effect.text))
    bare = not amounts and rows[0].unit == "multiple" and any(
        c.isdigit() and not any(p.source.start <= i < p.source.end for p in periods)
        for i, c in enumerate(effect.text, effect.start))
    display = keys(rows[0].metric_original)
    if len(periods) == 2 and periods[0].label == rows[1].period and causal.link.start >= effect.end:
        repeated = repeated_metric(effect, name, display)
        if repeated or (name == display and any(getattr(p, "tables", ()) for p in pages)):
            verify_breakdown(effect, periods, marker, rows[1], observations, pages)
        if repeated:
            name = display  # _endpoints verifies the names, dates, levels and signed delta.
    # A comparison may quote a delta and two named levels in reverse order,
    # or only dates. Never use a date-only match to establish a metric alias.
    if (not bare and len(parts) in (1, 2) and keys(rows[0].metric_original) == name
            and (not amounts or len(amounts) > len(periods))):
        event = original(effect, parts[0])
        if pair := _endpoints(event, name, rows, magnitude, direction, periods=periods):
            _, delta, first, last = pair
            return delta, [first, last], causal
    if any(not period.closing for period in periods):
        raise ValueError("Unverified reporting date on a level in the comparison")
    path = _series_rows(periods, rows, coordinates, observations, pages)
    if bare and path:
        causal = dimensionless_subject(causal, path, proof)
        subject = causal.subject
        amounts = dimensionless_pair(causal, path, periods, pages, proof)
    if not path or len(amounts) != len(path):
        raise ValueError("The selected source levels must match every period on the displayed path")
    check_alias(subject, path, periods, amounts, coordinates, observations, pages)
    if not details:
        verify_signed_amount(causal, path, amounts, observations, pages, proof)
    if len(parts) not in (1, 2):
        raise ValueError("The dated comparison must be local to this attribution")
    if not subject.end <= marker.start < amounts[0].start:
        raise ValueError("The source direction must belong to the declared subject")
    result = []
    for i, (row, period, amount) in enumerate(zip(path, periods, amounts, strict=True)):
        left = marker.end if i == 0 else periods[i-1].source.end
        check_level_window(effect, left, amount, period.source, "to" if i else "from")
        value = amount if bare else checked_level(amount, row, magnitude)
        result.append(ChangeEndpoint(row.id, row.period, row.raw_value, row.value, subject, period.source, value))
    return None, result, causal


def _difference(proof, window, effect, name, rows, marker, coordinates, observations, pages):
    """A contribution has its own change amount. Its parent supplies dates only."""
    dates = comparison_periods(window, rows, pages)
    if any(not p.closing for p in dates):
        raise ValueError("A component must have verified closing dates")
    dates.sort(key=lambda p: p.closing)
    if (len(dates) != 2 or len(list(_sentences(window.text))) != 1
            or not _series_rows(dates, rows, coordinates, observations, pages)
            or window.end > effect.start or keys(rows[0].metric_original) != name
            or mentions(_cut(proof, window.end-proof.start, effect.end-proof.start))):
        raise ValueError("A component requires one explicit, local reporting interval")
    subject = locate(effect, " ".join(name))
    difference = abs(Decimal(str(rows[1].value)) - Decimal(str(rows[0].value)))
    delta = _amount(effect, rows[0], False, delta=difference)
    if (not delta or not marker.end <= delta.start < delta.end <= subject.start
            or keys(effect.text[delta.end-effect.start:subject.start-effect.start]) != ("in",)
            or subject.end != effect.end):
        raise ValueError("The delta must belong to this component")
    return delta, [ChangeEndpoint(r.id, r.period, r.raw_value, r.value, subject, date.source, None)
                   for r, date in zip(rows, dates, strict=True)]


@dataclass(frozen=True)
class ResolvedMovement:
    """Immutable, page-located evidence available before the first word of prose."""
    causal: CausalEvidence
    rows: tuple[str, ...]
    levels: tuple[ChangeEndpoint, ...] = ()
    window: Reference | None = None
    delta: Reference | None = None
    period: ReportedPeriod | None = None
    activity: ActivityBinding | None = None
    series: SeriesInterval | None = None
    comparison_subject: ComparisonSubject | None = None
    offset_context: OffsetContext | None = None
    details: DetailComparison | None = None

    def writing_data(self, plan):
        data = dict(display_subject=plan.display_subject, direction=plan.direction, passage=plan.passage,
                    source_subject=self.causal.subject.text, evidence=self.causal.excerpt.text,
                    anchor=self.causal.anchor.text, window=self.window.text if self.window else None)
        graph = self.causal.graph
        if self.offset_context:
            data["offset_context"] = [self.offset_context.contributors.text, self.offset_context.offset.text]
        data["graph"] = dict(selected=graph.selected, event=self.causal.event.text, branches=[
            dict(node=b.node, parent=b.parent, role=b.role, link=b.link.text, reason=b.reason.text,
                 direction=b.direction, measure=b.measure.text if b.measure else None) for b in graph.branches])
        if reason := archived_reason(self.causal):
            data["graph_reason"] = reason
        elif self.causal.via and graph.origin == "legacy":
            data["via"] = [span.text.strip() for span in self.causal.via]
            data["cause_path"] = [
                dict(link=step.link.text, reason=step.reason.text, direction=step.direction,
                     measure=step.measure.text if step.measure else None) for step in self.causal.steps]
        if len(self.causal.passages) > 1:
            data["source_passages"] = list(self.causal.passages)
        anchors = self.causal.anchor_parts()
        if anchors != (self.causal.anchor,):
            data["anchor_parts"] = [part.text for part in anchors]
        if self.period:
            data["source_period"] = self.period.endpoint.source_period.text
        if self.activity:
            data["source_activity"] = self.activity.activity_span.text
        if self.series:
            data["explained_periods"] = [level.period for level in self.series.selected]
        return data


def resolve_movement(owner, plan, coordinates, observations, pages, *, retained=None, activity=None, offset_target=None):
    """Identical evidence checks at planning, composition, reload and publication."""
    activity = retained.activity if retained else activity
    if retained and (context := retained.offset_context):
        offset_target = context.subject, context.link.text
    result = _resolve(owner, plan, coordinates, observations, pages, retained, activity, offset_target)
    if activity:
        result = replace(result, activity=bind_activity(activity, plan, result))
    return result


def _resolve(owner, plan, coordinates, observations, pages, retained, activity, offset_target):
    if owner.relation != "reported_cause" or plan.passage not in owner.passage_ids:
        raise ValueError("The movement requires its own causal passage")
    span = cited_span(owner, plan.passage, pages)
    proof = span.source
    comparison = " to " in owner.scope
    if (comparison and isinstance(plan, Movement) and plan.window is None
            and len(span.parts) > 1 and span.parts[1][0] == plan.passage):
        from .exhibit_event_row import prose_after_table
        pair, _ = _rows(replace(owner, subject=plan.display_subject), coordinates, observations, plan.direction)
        proof = prose_after_table(span, plan, pair, coordinates, observations, pages)
    table = None
    if (not comparison and isinstance(plan, Movement) and not activity
            and any(ref.page != proof.page for ref in owner.evidence)
            and not _literal(proof.text, plan.evidence)):
        from .exhibit_page_break import continued_disclosure
        causal, period = continued_disclosure(owner, plan, coordinates, observations, pages)
        return ResolvedMovement(causal, (period.endpoint.observation,), period=period)
    if (not comparison and isinstance(plan, Movement)
            and not any(occurrences(proof.text, keys(plan.graph.event)))):
        from .exhibit_event_row import bind_event_row
        table = bind_event_row(owner, plan, coordinates, observations, pages)
        span, proof = table.span, table.span.source
    causal = resolve_cause(proof, plan, owner.subject, owner.scope, allow_alias=comparison and plan.window is None,
                           excerpt=retained.excerpt if retained else proof if table else None,
                           explicit=retained.source_subject if retained else getattr(plan, "source_subject", None),
                           activity=activity, table_event=table.event if table else None)
    window = locate(proof, plan.window) if plan.window is not None else None
    causal = replace(causal, passages=span.contributing(causal.excerpt, plan.passage, causal.subject, window))
    effect, marker = causal.event, causal.marker
    name = keys(causal.explicit_subject or owner.subject)
    if not comparison:
        from adaptive_document_agent.services.subject_references import _same_noun
        display = keys(plan.display_subject)
        if (plan.window is not None or keys(owner.subject) != display
                or len(list(_sentences(effect.text))) != 1
                or (causal.subject.end > marker.start and marker.text.casefold() not in {"higher", "lower"})):
            raise ValueError("Expected a single named, dated source effect")
        period = bind_single_period(owner, plan, causal, coordinates, observations, pages)
        if len(display) != len(name) or (isinstance(plan, Movement) and not table and name != display):
            period = verify_single_disclosure(causal, proof, plan, period, observations, pages)
        else:
            if (isinstance(plan, Movement) and not table and causal.subject.end <= marker.start
                    and keys(proof.text[:causal.subject.start-proof.start])[-1:]
                    in {("its",), ("their",), ("your",)}):
                raise ValueError("A shortened source name cannot resolve a different possessor")
            if any(not _same_noun(a, b) for a, b in zip(display, name)):
                raise ValueError("Expected a single named, dated source effect")
            period = bind_single_level(period, causal, observations)
        if table:
            period = replace(period, evidence_row=table.row)
        return ResolvedMovement(causal, (period.endpoint.observation,), period=period)
    rows, magnitude = _rows(replace(owner, subject=plan.display_subject), coordinates, observations, plan.direction)
    if marker.text.casefold() in RECOVERY_VERBS:
        from .exhibit_recovery_evidence import verify_recovery
        verify_recovery(causal, owner, rows, coordinates, observations, pages)
    series = None
    details = None
    offset_context = None
    if isinstance(plan, Movement) and not mentions(effect) and not activity:
        from .exhibit_offset import offset_interval
        offset_context = offset_interval(proof, causal, rows, observations, pages, window, offset_target)
        if offset_context:
            window = offset_context.comparison
    if window is not None:
        delta, levels = _difference(proof, window, effect, name, rows, marker, coordinates, observations, pages)
    else:
        series = series_interval(causal, rows, magnitude, coordinates, observations, pages)
        if not series:
            series = adjoining_interval(causal, rows, magnitude, coordinates, observations, pages, proof)
        if series:
            delta, levels = None, series.selected
        elif marker.start >= effect.end:
            raise ValueError("A follow-up direction requires the entire verified series")
        else:
            if (isinstance(plan, Movement) and not magnitude and rows[0].unit == "currency"
                    and all(row.value < 0 for row in rows)
                    and sum(not b.parent and bool(b.measure) for b in causal.graph.branches) >= 2):
                from .exhibit_detail_comparison import verify_details
                details = verify_details(causal, proof, rows, observations, pages)
                magnitude = True
            delta, levels, causal = _levels(causal, name, rows, magnitude, coordinates, observations, pages,
                                            plan.direction, proof, details=details)
        check_direction(levels, magnitude, plan.direction)
    if details or (isinstance(plan, Movement) and not window
                   and keys(plan.graph.event) == (*keys(effect.text), ".")):
        from .exhibit_inline_clause import check_inline_levels
        if series or delta:
            raise ValueError("A clause locator needs an inline comparison")
        check_inline_levels(causal, proof, levels, magnitude, observations, pages, details=details)
    comparison_subject = None
    if causal.reader_noun is not None:
        from .exhibit_comparison_subject import verify_reader_series
        if series or window or delta:
            raise ValueError("A reader noun needs its own inline comparison")
        comparison_subject = verify_reader_series(causal, proof, levels, coordinates, observations, pages, magnitude)
    return ResolvedMovement(causal, (levels[0].observation, levels[-1].observation), tuple(levels),
                            window, delta, series=series, comparison_subject=comparison_subject,
                            offset_context=offset_context, details=details)


def bind_movement(owner, plan, coordinates, observations, pages, copy, *, retained=None, activity=None, offset_target=None):
    resolved = resolve_movement(owner, plan, coordinates, observations, pages, retained=retained, activity=activity,
                                offset_target=offset_target)
    causal, levels = resolved.causal, resolved.levels
    graph_copy = None
    if isinstance(plan, Movement):
        if not isinstance(copy, GraphCopy):
            raise ValueError("A declared graph requires bound branch phrases")
        if resolved.comparison_subject:
            NamedGraphCopy.model_validate(copy.model_dump())
        graph_copy = copy.model_dump_json()
        copy = copy.projected(plan)
    lead, mention = _visible_slot(owner, plan, copy, causal)
    binding = AttributionProof(plan.display_subject, causal.link, causal.anchor, resolved.window, lead,
                               copy.form, copy.link, copy.emphasis, causal.excerpt, causal.explicit_subject,
                               resolved.activity, causal.via, causal.steps, causal.passages, causal.graph,
                               plan.graph.model_dump_json() if isinstance(plan, Movement) else None, graph_copy,
                               series=resolved.series, comparison_subject=resolved.comparison_subject,
                               offset_context=resolved.offset_context, details=resolved.details)
    if resolved.period:
        edge = SingleChange(owner.subject, mention, plan.passage, plan.direction, causal.marker, causal.event,
                            causal.reason, resolved.period, binding)
    else:
        edge = ChangeEvidence(owner.subject, mention, plan.passage, plan.direction, causal.marker, causal.event,
                              causal.reason, resolved.delta, levels[0], levels[-1], levels[1:-1], binding)
    return replace(owner, mention=mention, change=edge, rows=resolved.rows)


def _visible_slot(owner, plan, copy, causal):
    lead, phrase = select_lead(owner.subject, plan.direction, copy)
    if copy.emphasis and not {"primarily", "mainly", "largely", "principally"} & set(keys(causal.link.text)):
        raise ValueError("Cannot strengthen a reported reason into the primary cause")
    if owner.text != lead + copy.reason:
        raise ValueError("The authored reason lost its declared source anchor")
    negation = {"not", "never", "neither", "without", "no"}
    if negation.intersection(keys(copy.reason)) - set(keys(causal.reason.text)):
        raise ValueError("The reason cannot introduce a negation")
    archived = archived_reason(causal)
    if archived and copy.reason != archived and any(b.role == "offsets" for b in causal.graph.branches):
        raise ValueError("Retain both contributor and offset evidence in their own roles")
    if causal.graph.origin == "legacy" and copy.reason != archived:
        _check_archived_reason(causal, copy)
    if any(s.text.endswith((".", "!", "?", "。")) for s in list(_sentences(copy.reason))[:-1]):
        raise ValueError("A reason cannot add an independent statement")
    start = lead.index(phrase)
    return lead, Mention(start, start + len(phrase), phrase, "reference", "different")


def _check_archived_reason(causal, copy):
    cursor = 0
    for index, role in enumerate((*causal.via, *causal.anchor_parts())):
        matches = list(occurrences(copy.reason[cursor:], keys(role.text)))
        if len(matches) != 1:
            raise ValueError("The reason needs its unique source anchor and intermediate evidence in order")
        if 0 < index < len(causal.steps):
            check_visible_link(copy.reason[cursor:cursor+matches[0].start], causal.steps[index])
        cursor += matches[0].end


def select_lead(subject, direction, copy):
    prefix, phrase, links = forms(subject, direction)[copy.form]
    if copy.link not in links or not copy.reason.strip() or copy.reason != copy.reason.strip():
        raise ValueError("Invalid causal wording choice")
    link = " ".join(filter(None, (copy.emphasis, copy.link)))
    return f"{prefix}{phrase} {link} ", phrase


def rebind_movement(owner, coordinates, observations, pages):
    edge = owner.change
    proof = edge.attribution
    fields = dict(display_subject=proof.display_subject, direction=edge.direction, passage=edge.passage,
                  evidence=proof.excerpt.text, source_subject=proof.source_subject or edge.subject,
                  anchor=proof.anchor.text, window=proof.window.text if proof.window else None)
    plan = (Movement(**fields, graph=GraphDeclaration.model_validate_json(proof.declared_graph))
            if proof.declared_graph is not None else QuotedMovement(**fields))
    copy = (GraphCopy.model_validate_json(proof.graph_copy) if proof.graph_copy else
            CauseCopy(form=proof.form, link=proof.link, emphasis=proof.emphasis,
                      reason=owner.text.removeprefix(proof.lead)))
    return bind_movement(owner, plan, coordinates, observations, pages, copy, retained=proof)
