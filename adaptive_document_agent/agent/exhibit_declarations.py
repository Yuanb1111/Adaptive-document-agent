"""Writer-owned subjects and evidence links. The writer never supplies offsets or row IDs."""
from dataclasses import replace
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator
from pydantic.json_schema import SkipJsonSchema

from adaptive_document_agent.services.claim_facts import BoundNarrative, Fact, Reference, Role, tokens
from adaptive_document_agent.services.number_words import cardinal_claim_text
from adaptive_document_agent.services.qualification_terms import qualification_limits

from .chart_driver_periods import scoped_driver_schema, unbound_comparison
from .exhibit_predicates import decision_arguments, local_term
from .exhibit_wording import FullWording, Wording, bind_decision, bind_wording

# Accept existing records on reload. Only whole prose is offered to a new writer.
StatementWording = FullWording | SkipJsonSchema[Wording]

_LEGACY_SUBJECT_RULES = (
    ' For each judgment, qualification and driver separately, choose its semantic subject, its role '
    'or relation and the original passage IDs supporting that specific statement. The subject names '
    'the precise concept, measure and population in context. It need not be copied into the prose. '
    'Use complete wording for every statement. Write the full reader text once in wording.body, '
    'including spaces and punctuation. Copy an exact whole reference from body into mention. '
    'Use one occurrence except in a prospective comparison of the same named measure. When '
    'the name occurs twice, mark the same literal name in mention, put the next period before '
    'the first name and the latest matching period before the second. Declare one judgment '
    'predicate covering the comparison through the second name, e.g. "fall below the latest '
    'annual cost", term "below", role intended_outcome. Cite a passage naming that measure. '
    'Never append a label or split a word to create a mention. Use the complete body format for '
    'new copy. For example, subject "Staffing capacity", '
    'wording {"body":"Can available staff hours cover the shift?","mention":"available staff hours",'
    '"link":"paraphrase"}. Choose name for a full name or a short label. Include enough context '
    'in the sentence to distinguish its subject from every other measure on the page. A reference '
    'needs a clear antecedent on this exhibit. Never put the canonical subject in mention '
    'when the body uses a shorter reference. For a shortened name referring to a prior named '
    'judgment or qualification, copy the actual referring words into mention. Use the detailed '
    'reference link when the same name is present in both passages. Choose antecedent and its '
    'antecedent_passage, then passage for this statement. Copy source_form as the complete '
    'name in that passage with the same noun form as the visible reference. Copy predicate '
    'as two or more consecutive words directly after the name in both texts, excluding a '
    'leading form of be. For example, if the judgment names training grants and the source '
    'says "Training grants are available nationwide", use subject "Training grants", body '
    '"The grants are available nationwide.", mention "The grants", source_form "Training grants", '
    'predicate "available nationwide". Otherwise prefer a precise full name in the body. '
    'An aspect tests a component or exposure without '
    'equating it to the whole. For a causal explanation, the subject is the affected measure. '
    'Prefer the full source measure as the visible subject of each driver. For example, write '
    '"attributes the decrease in available hours to volunteer schedules" with mention "available hours". '
    'Keep separate reporting windows and their causes in separate drivers. Use the two outer '
    'endpoints only when the source attributes the entire movement to that cause. For a definition '
    'or policy, repeat the full name after "reports that" with the context-only scope. '
    'If the text instead attributes a change '
    'such as "the increase", mark exactly those visible words in mention. Use a change link '
    'with direction, passage and the original source_subject. Select the exact two-period '
    'scope. The same passage must name the measure, report this change between both endpoints '
    'and explain it. Never put a synthesized measure plus change in mention. Preserve the distinction '
    'between a change in the whole and a change in a component. Prefer self-contained names. Never '
    'attribute an effect to a different measure. Use at most eight distinct passages across judgment '
    'and qualification together. '
)

_ANNOTATIONS = (
    'The judgment is a single forward-looking test. In arguments identify each change-like expression '
    'used as a hypothetical input, intended outcome, proposed activity or resource use. Each argument '
    'needs its own role, supporting judgment passage and term (the single word expressing the change). '
    'Use role "resource_use" when a change word names what resources would be used for. '
    'This includes words inside a compound noun or coordinated list. Mark the resource in mention. '
    'Copy action (the prospective link), purpose (its complete object), and term (only the relevant '
    'word in that object) from wording. In "Can staff hours cover training and service improvement '
    'projects?" action is "cover", purpose is "training and service improvement projects" and term '
    'is "improvement". Select one passage and copy source_resource and source_purpose from ONE '
    'original sentence linking them, e.g. "staff hours" and "service improvement projects". '
    'Include the exact source_resource once in the semantic subject. Use that name in mention '
    'or mark a paraphrase or reference there. Keep the same activity term in both phrases. '
    'Never use this role for a change in the resource itself, a measured result or a historical trend. '
    'When the predicate belongs to the subject marked in wording.mention, set owner to "judgment" '
    'and copy only the local predicate words into predicate. Use the term alone if unique, otherwise '
    'include adjacent words to identify one occurrence. For a shared subject, make a separate link '
    'for EACH predicate. In "Can attendance rise in spring and hold steady in winter?" the subject '
    'is attendance. The two predicates are "rise in spring" and "hold steady in winter". '
    'Never join separated words into an invented phrase. For an independent subject or a change '
    'inside the mention, use phrase instead. Copy a unique continuous phrase including its subject '
    'or object. In "Can membership growth pay for training?" mark "growth" in "membership growth". '
    'Do not annotate ordinary activities, objects or verbs without a change in direction. Use [] when '
    'there is no such expression. These are analytical questions grounded in the evidence. '
    'Never tag a reported movement, an achieved result, a forecast value or a measured target as an '
    'argument. In qualification, prefer qualitative wording. If an essential named term has a '
    'duration limit, use a duration_limit modifier. Copy the complete name, comparison, count and '
    'unit together from one qualification passage, for example "registration window of up to 14 days". '
    'Use the identical phrase in wording and phrase. Preserve the population and all restrictions. '
    'If the visible aspect is the condition itself, include source_subject and source_recipient. '
    'Copy the qualified subject from your semantic subject and its source sentence. Copy the '
    'complete recipient, including its determiner, immediately before the condition in the source. '
    'The same passage must explicitly connect this subject to the same term and recipient. '
    'For example, "We offer our members access terms of up to 6 hours. Bookings are subject to '
    'the access terms offered to our members." supports source_subject "Bookings", source_recipient '
    '"our members" and phrase "access terms of up to 6 hours". Mark the phrase as an aspect. '
    'Never use this for observed durations, reporting periods, forecasts, ranges or measurements. '
    'For a scope_limit explaining what the subject does not measure, use excluded_measure '
    'when a change-like modifier begins the excluded object. State the supported basis first. '
    'Name the measure in mention, then copy the negative predicate and its whole final object '
    'separately. In "After registration, attendance does not measure expanded access." use '
    'source_subject "attendance", basis "registration", predicate "does not measure" and '
    'excluded "expanded access". Copy source_subject from the subject and basis from the '
    'wording before mention. Both must occur together in one sentence of the selected passage. '
    'Do not use this for a change in a displayed series or as proof about the excluded object. '
    'Use the other modifiers only for a change-like word inside an exact multiword '
    'activity or category name printed in its own cited passage. Copy that name as phrase and the '
    'single modifying word as term. Otherwise use []. When a qualification names a risk or condition '
    'with directional wording, include its subject and the change together in mention and cite the '
    'passage containing that phrase. Keep measured results separate. Do not introduce any historical comparison in '
    'either field. '
)

_LEGACY_RELATIONS = (
    'In drivers identify the relationship to the cited source. Keep all reporting dates '
    'and previous-period references in the selected scope, outside the driver wording. '
    'For a half or quarter qualifying an operating activity choose the operating_cause relation. '
    'Copy display_subject from the affected row metric or category. Choose one passage from this '
    'driver. Copy source_subject (the affected measure), source_activity '
    '(the complete timed activity including its direction) and timing (only the half or quarter name) '
    'verbatim from one sentence that links them to the reported endpoint. Mark the affected measure '
    'in wording.mention. Copy the separate, unique timed activity from your wording into activity. '
    'Both activity phrases must contain timing. Exclude the outcome and causal connector. For example, '
    'in "attributes delays to fewer deliveries during the third quarter", the measure is delays, '
    'activity is "fewer deliveries during the third quarter" and timing is "third quarter". '
    'Separate the cause of a component movement from its effect on a broader measure. When both '
    'are material, write two distinct drivers within the limit. First explain the component. '
    'For the broader effect use a relation object with kind and component_driver (the earlier '
    'driver number starting at 1 on this exhibit). Name the broader subject, use the same scope, '
    'and select the passage proving the connection. For example, a report might attribute '
    'dispatch delays to staff absences and say that these delays partly offset the improvement '
    'in delivery time. The first driver would say "attributes dispatch delays to staff absences." '
    'The linked driver would say "reports that dispatch delays partly offset the improvement '
    'in delivery time." Its subject is delivery time and the relation is '
    '{"kind":"partly_offsets","component_driver":1}. For component_of name both the component '
    'and the whole as in their shared source statement. Link to the earlier component driver. '
    'If a singular determiner in the membership predicate could read as a number, use the '
    'detailed component_of relation. Copy source_whole, source_link and source_component '
    'from one sentence of passage, and source_component also from component_passage of the '
    'earlier driver. For "The fleet includes vans", these are "fleet", "includes", "vans". '
    'Copy the complete membership predicate after the component from your wording, e.g. '
    '"is one part of the fleet". Prefer wording without a numeral. Do not express '
    'a relationship with a count, even a spelled-out numeral. This applies to ALL driver wording. '
    'Never imply that the component alone explains the whole. Each driver must stand alone. '
    'Choose the proof and exact subject first. Give each driver a single attribution. The '
    'renderer supplies "For [scope], the source " before the wording. Start with a reporting '
    'verb such as attributes, describes, or reports. Preserve qualifications in the same claim. '
    'Use brief affirmative clauses and avoid explanatory asides about other metrics. Keep the '
    'whole driver within 600 characters, judgment within 600 and qualification within 870.'
)

AUTHOR_RULES = _LEGACY_SUBJECT_RULES + _ANNOTATIONS + _LEGACY_RELATIONS
COPY_RULES = _ANNOTATIONS + (
    'Use body for the complete text and mention for its exact visible expression. Use name for a '
    'literal subject, paraphrase for a rephrasing, aspect for a distinct facet or reference for a '
    'clear antecedent on this exhibit. If naming a measure twice in a prospective comparison, '
    'mark its common name and bind both operands in a single intended_outcome predicate. For an '
    'operating cause copy the exact timed phrase from the body into activity. For a detailed '
    'membership copy the complete membership predicate after the component into predicate. '
    'Keep judgments and drivers within 600 characters each and qualifications within 870.'
)


class _Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Term(_Closed):
    phrase: str = Field(min_length=2, max_length=180)
    term: str = Field(min_length=1, max_length=48)
    passage: str


ArgumentRole = Literal["hypothetical_input", "intended_outcome", "proposed_activity"]


class Argument(_Term):
    role: ArgumentRole


class ResourceUse(_Closed):
    """A prospective allocation with independent resource and activity anchors."""
    role: Literal["resource_use"]
    passage: str
    source_resource: str = Field(min_length=1, max_length=240)
    source_purpose: str = Field(min_length=2, max_length=240)
    action: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=2, max_length=240)
    term: str = Field(min_length=1, max_length=48)


class SubjectPredicate(_Closed):
    """A local predicate whose subject is the judgment's already anchored mention."""
    owner: Literal["judgment"]
    predicate: str = Field(min_length=1, max_length=180, description=(
        "Unique literal wording containing term, separate from the subject. Never repeat an omitted subject."))
    term: str = Field(min_length=1, max_length=48)
    role: ArgumentRole
    passage: str


class Modifier(_Term):
    role: Literal["activity_name", "category_name"]


class ExcludedMeasure(_Closed):
    role: Literal["excluded_measure"]
    passage: str = Field(min_length=1)
    source_subject: str = Field(min_length=1, max_length=200)
    basis: str = Field(min_length=1, max_length=200)
    predicate: str = Field(min_length=1, max_length=180)
    excluded: str = Field(min_length=1, max_length=240)


class DurationLimit(_Closed):
    role: Literal["duration_limit"]
    passage: str
    phrase: str = Field(min_length=1, max_length=240)


class ScopedDurationLimit(DurationLimit):
    """Declare both participants when the visible aspect is the entire limit."""
    source_subject: str = Field(min_length=1, max_length=200)
    source_recipient: str = Field(min_length=1, max_length=240)


class _Statement(_Closed):
    @staticmethod
    def _wire_properties(schema):
        # Pydantic gives a union field an automatic title even when its
        # legacy member is read-only. A native reference must stand alone.
        field = schema["properties"]["wording"]
        if set(field) == {"$ref", "title"}:
            del field["title"]

    model_config = ConfigDict(json_schema_extra=_wire_properties)

    # The native structured writer emits keys in schema order. Bind evidence
    # and intent before prose, then label only spans of the finished text.
    passages: list[str] = Field(min_length=1, max_length=8)
    subject: str = Field(min_length=1, max_length=200, description=(
        "Semantic subject supported by this field's evidence. Its visible expression goes in wording."))

    @property
    def text(self):
        return self.wording.text

    def projected(self):
        if isinstance(self.wording, FullWording):
            return self
        wording = self.wording.separated(self.subject)
        if not isinstance(self, DecisionTest):
            wording = wording.projected()
        if len(wording.text) > (870 if isinstance(self, Qualification) else 600):
            raise ValueError("Projected wording exceeds the field limit")
        return self if wording is self.wording else self.model_copy(update={"wording": wording})


class DecisionTest(_Statement):
    role: Literal["feasibility_test", "risk_test", "decision_criterion"]
    wording: StatementWording
    arguments: list[ResourceUse | SubjectPredicate | Argument] = Field(max_length=8)


class Qualification(_Statement):
    role: Literal["uncertainty", "scope_limit", "source_condition"]
    wording: StatementWording
    modifiers: list[Modifier | ScopedDurationLimit | DurationLimit | ExcludedMeasure] = Field(max_length=4)


class WiderEffect(_Closed):
    """A source-defined link, local to one exhibit and reporting window."""
    kind: Literal["contributes_to", "partly_offsets", "component_of"]
    component_driver: int = Field(ge=1, le=3, description="Earlier component driver on this page, starting at 1.")


class ComponentMembership(WiderEffect):
    """Disambiguate the exact two sources and the predication in the wider explanation."""
    kind: Literal["component_of"]
    passage: str = Field(min_length=1)
    component_passage: str = Field(min_length=1)
    source_component: str = Field(min_length=1, max_length=200)
    source_whole: str = Field(min_length=1, max_length=200)
    source_link: str = Field(min_length=1, max_length=120)
    predicate: str = Field(min_length=1, max_length=300)


class OperatingCause(_Closed):
    """A timed business activity in a single cited statement. No model-supplied dates or offsets."""
    kind: Literal["operating_cause"]
    display_subject: str = Field(min_length=1, max_length=240)
    passage: str = Field(min_length=1)
    source_subject: str = Field(min_length=1, max_length=240)
    source_activity: str = Field(min_length=1, max_length=400)
    timing: str = Field(min_length=1, max_length=64)
    activity: str = Field(min_length=1, max_length=400)


class Attribution(_Statement):
    """Give one qualitative explanation for this subject and period. Start the wording
    with a reporting verb. Leave quantities and spelled-out counts in the evidence.
    """

    scope: str = Field(min_length=1, max_length=160)
    passages: list[str] = Field(min_length=1, max_length=16)
    relation: (Literal["reported_cause", "definition", "source_assessment", "reported_context"]
               | WiderEffect | ComponentMembership | OperatingCause)
    wording: StatementWording

    def driver_fields(self):
        return dict(scope=self.scope, description=self.text, passages=self.passages)


class DeclaredExhibit(_Closed):
    judgment: DecisionTest
    qualification: Qualification
    drivers: list[Attribution] = Field(max_length=4)

    @model_validator(mode="after")
    def local_effects(self):
        for index, driver in enumerate(self.drivers):
            link = driver.relation
            if not isinstance(link, WiderEffect):
                continue
            if link.component_driver > index:
                raise ValueError("An effect requires an earlier component on this exhibit")
            component = self.drivers[link.component_driver - 1]
            if component.scope != driver.scope:
                raise ValueError("A component and its wider effect must share a scope")
            if isinstance(component.relation, WiderEffect):
                raise ValueError("A wider effect must identify its component directly")
        return self

    @property
    def passages(self):
        return list(dict.fromkeys(self.judgment.passages + self.qualification.passages))

    def copy_fields(self):
        return dict(judgment=self.judgment.text, qualification=self.qualification.text,
                    passages=self.passages, drivers=[d.driver_fields() for d in self.drivers], declaration=self)


def declared_schema(ref, options, *, scope_count=None):
    if scope_count is None:
        driver = scoped_driver_schema(Attribution, ref, options)
    else:
        driver = create_model(f"IndexedDriver_{ref}", __base__=Attribution, scope=(
            int, Field(strict=True, ge=1, le=scope_count, description=(
                "Integer key in this finding's scope_index. Use only this finding's own period choices."))))
    return create_model(f"DeclaredExhibit_{ref}", __base__=DeclaredExhibit,
                        drivers=(list[driver], Field(max_length=4)))


def _modifier(field, arg, proofs):
    if arg.passage not in field.passages:
        raise ValueError("A term must cite its own field evidence")
    context, start, end = local_term(field.text, arg.phrase, arg.term)
    proof = proofs[arg.passage]
    def words(text):
        return [t.value for t in tokens(text) if t.value != "-"]
    label, original = words(context.text), words(proof.text)
    if (len(label) < 2 or not all(word.isalpha() for word in label)
            or not any(original[i:i+len(label)] == label for i in range(len(original)))):
        raise ValueError("A named modifier must match its own literal source phrase")
    return Fact(Role.MODIFIER, start, end, field.text[start:end], (proof,),
                subject=context.text, relation=arg.role)


def bind_statements(declaration, source):
    """Check each citation against its own original page, never the pooled slide proofs."""
    proofs = {}
    for key in declaration.passages:
        if key not in source:
            raise ValueError(f"Unknown declaration passage {key!r}")
        page, start, end = source.spans[key]
        original = source.pages[page]
        if (not 0 <= start < end <= len(original) or original[start:end] != source[key].text
                or source[key].page != page):
            raise ValueError(f"Stale original passage {key!r}")
        proofs[key] = Reference(page, start, end, original[start:end])
    test = declaration.judgment.projected()
    fields = []
    limit = declaration.qualification.projected()
    for statement, role in ((test, Role.DECISION), (limit, Role.LIMITATION)):
        if issue := unbound_comparison(statement.text):
            raise ValueError(f"{role.value}: {issue}")
        ids = tuple(dict.fromkeys(statement.passages))
        fact = Fact(role, 0, len(statement.text), statement.text, tuple(proofs[k] for k in ids),
                    subject=statement.subject, relation=statement.role, passage_ids=ids)
        fields.append(bind_decision(fact, test) if role == Role.DECISION else
                      bind_wording(fact, statement.wording, earlier=fields))
    single_test = not (any(c.isdigit() for c in cardinal_claim_text(test.text))
                       or any(c in test.text.rstrip().rstrip(".?!。？！") for c in ".;!?。；！？\n"))
    if test.arguments and not single_test:
        from .exhibit_question_spans import repeated_window
        if not repeated_window(test, fields[0], proofs):
            raise ValueError("Decision arguments require one unquantified test without dates")
    arguments = decision_arguments(test, fields[0], proofs)
    from adaptive_document_agent.services.decision_comparisons import check_counterpart, validate_comparison
    validate_comparison(fields[0], arguments)
    for argument in arguments:
        check_counterpart(fields[0], argument)
    if single_test and not test.arguments:
        from .exhibit_purposes import recover_resource_use
        arguments = recover_resource_use(test, fields[0], proofs)
    from adaptive_document_agent.services.measurement_scope import bind_exclusion
    exclusions = [m for m in limit.modifiers if isinstance(m, ExcludedMeasure)]
    exclusion = bind_exclusion(fields[1], fields[0], exclusions[0] if exclusions else None)
    if exclusions and (not exclusion or len(exclusions) != 1):
        raise ValueError("An excluded measure requires its own scope predicate, subject and cited basis")
    if exclusion:
        fields[1] = replace(fields[1], exclusion=exclusion)
    limits = qualification_limits(fields[1], [m for m in limit.modifiers if isinstance(m, DurationLimit)], proofs)
    offset = len(test.text) + 1
    modifiers = tuple(replace(f, start=f.start + offset, end=f.end + offset)
                      for f in (_modifier(limit, arg, proofs) for arg in limit.modifiers if isinstance(arg, Modifier)))
    terms = sorted(arguments + modifiers, key=lambda fact: fact.start)
    if any(left.end > right.start for left, right in zip(terms, terms[1:])):
        raise ValueError("A term cannot have overlapping roles")
    return (*fields, BoundNarrative.compose(*fields, arguments, modifiers, limits))


def _matches(stored, fact):
    """JSON arrays become tuples again only in the two tuple-valued fields."""
    if not isinstance(stored, dict):
        return False
    return {**stored, "evidence": tuple(stored.get("evidence", ())),
            "rows": tuple(stored.get("rows", ()))} == fact.record()


def _verify_drivers(declaration, source, saved, page, options, display, statements):
    from .chart_decision_context import SourceDriver
    from .chart_driver_periods import driver_periods
    from .chart_operating_timing import OPERATING_WINDOW
    from .exhibit_changes import needs_change
    from .change_evidence import check_separate_causes
    from .exhibit_facts import bind_driver, period_facts

    stored = saved.get("drivers", [])
    visible = page.source_context
    if not len(stored) == len(declaration.drivers) == len(visible):
        raise ValueError("Stale retained driver count")
    coordinates, observations, pages = {}, None, ()
    from .exhibit_plan import Authorship
    authorship = Authorship.model_validate(saved["authorship"]) if "authorship" in saved else None
    if authorship and not options:
        raise ValueError("Missing retained driver period choices")
    recheck = (bool(options["single_periods"] or options["comparisons"] or saved.get("periods"))
               if authorship else any(needs_change(d) or OPERATING_WINDOW.search(d.text)
                                      or isinstance(d.relation, OperatingCause) for d in declaration.drivers))
    if recheck:
        periods = saved.get("periods", {})
        if not options or not periods:
            raise ValueError("Missing retained operating periods")
        if display is not None:
            result, primary = display
            pages = result.document.pages
            endpoints = {}
            current = driver_periods(result, primary, page.companion_ids, evidence=endpoints)
            if current != options:
                raise ValueError("Stale retained operating periods")
            observations = {o.id: o for o in result.observations}
        else:
            endpoints = {label: [tuple(f["rows"]) for f in records] for label, records in periods.items()}
        coordinates = period_facts(options, endpoints)
        if (coordinates.keys() != periods.keys() or any(
                len(periods[k]) != len(group) or not all(_matches(a, b)
                    for a, b in zip(periods[k], group, strict=True)) for k, group in coordinates.items())):
            raise ValueError("Stale retained operating row evidence")
    verified = authorship.verify(declaration, source, options, coordinates, observations, pages) if authorship else None
    if verified is not None and any(
            not any(proof.page == q.page and q.text in proof.text for proof in page.all_context_evidence)
            for q in verified.quotations):
        raise ValueError("Missing retained exhibit quotation")
    earlier = []
    for statement, record, published in zip(declaration.drivers, stored, visible, strict=True):
        row = SourceDriver(**statement.driver_fields())
        driver, explanation, terms = bind_driver(row, source, options, statement, coordinates, observations,
                                                  movement=authorship.movement(len(earlier)) if authorship else None,
                                                  earlier=earlier, statements=statements, pages=pages)
        earlier.append(explanation)
        conditions = record.get("conditions", [])
        if (driver.model_dump() != published.model_dump() or not _matches(record.get("explanation"), explanation)
                or len(conditions) != len(terms)
                or not all(_matches(a, b) for a, b in zip(conditions, terms))):
            raise ValueError("Stale retained driver binding")
        published._source_fact = driver._source_fact
        published._display_topic = driver._display_topic
    check_separate_causes(earlier)
    return verified.component if verified is not None else None


def restored_decisions(selection, record, context, *, displays=None):
    """Recompile exact retained copy from the current source instead of trusting saved offsets."""
    from .chart_passages import ExhibitPassages

    bindings = record.get("fact_bindings", {})
    planned = record.get("fact_protocol") == 2
    if planned and set(bindings) != {d.insight_id for d in selection.decisions if d.page}:
        raise ValueError("Missing or detached retained page facts")
    if not bindings:
        return {}
    source = None
    result = {}
    for item in selection.decisions:
        page = item.page
        saved = bindings.get(item.insight_id)
        if not page:
            continue
        if planned and (not saved or not saved.get("authorship") or not saved.get("declaration")
                        or not page.message.startswith(item.reason + " ")):
            raise ValueError("Missing retained two-stage authorship")
        if not saved or not page.message.startswith(item.reason + " "):
            continue
        if not saved.get("declaration"):
            result[item.insight_id] = item.reason
            continue
        declaration = DeclaredExhibit.model_validate(saved["declaration"])
        judgment = declaration.judgment.projected().text
        text = judgment + " " + declaration.qualification.projected().text
        if (item.reason != judgment
                or not (page.message == text or page.message.startswith(text + " "))):
            if planned:
                raise ValueError("Retained message diverged from the approved fact plan")
            # A freshly revised page cannot inherit a previous decision's roles.
            continue
        if source is None:
            source = ExhibitPassages(context["source_pages"])
        decision, limitation, bound = bind_statements(declaration, source)
        if planned and displays is not None and item.insight_id in displays and any(c.isdecimal() for c in decision.subject):
            from .exhibit_subject import bind_numbered_subject
            current, primary = displays[item.insight_id]
            decision = bind_numbered_subject(decision, primary, {o.id: o for o in current.observations},
                                             current.document.pages)
            bound = replace(bound, statements=(decision, limitation))
        if decision.comparison:
            from .comparison_rows import bind_comparison_rows
            if displays is None or item.insight_id not in displays:
                raise ValueError("Missing displayed comparison rows")
            current, primary = displays[item.insight_id]
            decision = bind_comparison_rows(decision, {o.id: o for o in current.observations},
                                            set(primary) | set(page.companion_ids))
            bound = replace(bound, statements=(decision, limitation))
        component = _verify_drivers(declaration, source, saved, page,
                                    record.get("driver_periods", {}).get(item.insight_id),
                                    displays[item.insight_id] if displays is not None else None, bound.statements)
        if component:
            limitation = replace(limitation, table_component=component)
            bound = replace(bound, statements=(decision, limitation))
        if not (_matches(saved.get("judgment"), decision) and _matches(saved.get("qualification"), limitation)):
            raise ValueError("Stale retained narrative binding")
        for name, terms in (("objectives", bound.arguments), ("modifiers", bound.modifiers),
                            ("qualification_limits", bound.limits)):
            stored = saved.get(name, [])
            if len(stored) != len(terms) or not all(_matches(s, t) for s, t in zip(stored, terms)):
                raise ValueError(f"Stale retained {name} binding")
        for proof in source.citations(declaration.passages):
            if not any(q.page == proof.page and proof.text in q.text for q in page.all_context_evidence):
                raise ValueError("Missing retained narrative proof")
        if (bound.limits or decision.comparison or decision.numbered_subject or limitation.subject_reference
                or component or any(item._source_fact and item._source_fact.subject_reference for item in page.source_context)):
            page._bound_narrative = bound
        result[item.insight_id] = bound
    return result
