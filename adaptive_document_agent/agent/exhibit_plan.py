"""Separate semantic decisions from reader copy. Neither phase may edit the other's fields."""
from typing import Annotated, Literal, get_args

from pydantic import Field, create_model, field_validator
from pydantic.json_schema import SkipJsonSchema
from typing_extensions import TypeAliasType

from adaptive_document_agent.services.claim_facts import Fact, Role, TableComponent
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from adaptive_document_agent.services.relation_spans import keys, occurrences

from .chart_driver_periods import check_period_groups
from .exhibit_scopes import (
    Background, Comparison, DatedScope, PeriodCatalog, PeriodOption, Scope, SinglePeriod, archived_label,
)
from .exhibit_declarations import (
    Argument, DeclaredExhibit, DurationLimit, ExcludedMeasure, Modifier, ResourceUse,
    ScopedDurationLimit, SubjectPredicate, WiderEffect,
)
from .exhibit_causality import ArchivedMovement, Movement, QuotedMovement
from .exhibit_graph_copy import graph_length_options
from .exhibit_basis import SeriesBasis, verify_basis, verify_basis_copy
from .exhibit_components import bind_component, total_label
from .exhibit_effects import EffectLink, MemberLink, SourcedEffect, verify_effect_link
from .exhibit_movement import CauseCopy, GraphCopy, NamedGraphCopy, forms, resolve_movement, select_lead
from .exhibit_wording import FullWording, Link, ReferenceLink, Wording
from .exhibit_schema import choose_last
from .exhibit_quotations import Quotation, SentenceSelection, checked_quotations, selection_schema


class Subject(Closed):
    subject: str = Field(min_length=1, max_length=200)
    passages: list[str] = Field(min_length=1, max_length=8)

    @field_validator("subject")
    @classmethod
    def meaningful(cls, subject):
        if subject != subject.strip() or not any(c.isalpha() for c in subject):
            raise ValueError("Expected a complete semantic subject")
        return subject


class _Topic(Subject):
    """Choose supporting passages and the analytical role before naming the topic."""
    model_config = choose_last("subject")
    subject: str = Field(
        min_length=1, max_length=200, pattern=r"^\S(?:[^\r\n]*[^\s,;:，；：、…])?$",
        description=(
            "One short, complete noun phrase naming the issue supported by these passages. "
            "Keep essential distinctions. Reserve the sentence and explanation for the later writing step. "
            "Use a shorter complete name if needed. Never cut a word, use an ellipsis or pad the ends."
        ),
    )

    @field_validator("subject")
    @classmethod
    def complete_ending(cls, subject):
        if subject.endswith("..."):
            raise ValueError("A topic must not end in an ellipsis")
        return subject


class Question(_Topic):
    role: Literal["feasibility_test", "risk_test", "decision_criterion"]


class ScopeContrast(Closed):
    """A joint disclosure and a separately identified constituent."""
    group: str
    group_passage: str
    item: str
    item_passage: str

    @property
    def joint_name(self):
        return not total_label(self.group) and any(occurrences(self.group, keys(self.item)))


class Limit(_Topic):
    role: Literal["uncertainty", "scope_limit", "source_condition"]
    contrast: ScopeContrast | None


class Activity(Closed):
    """A source-timed activity. For a dated change and its reasons use reported_cause with movement."""
    kind: Literal["operating_cause"]
    display_subject: str
    passage: str = Field(description="One cited passage whose same sentence links the subject, endpoint, activity and timing.")
    source_subject: str
    source_activity: str = Field(description="Copy the complete activity including its timing from that sentence.")
    timing: str = Field(description="Copy only the half or quarter name within source_activity. Never use a reporting date.")


class Membership(WiderEffect):
    kind: Literal["component_of"]
    passage: str
    component_passage: str
    source_component: str
    source_whole: str
    source_link: str


class Driver(Subject):
    """Lossless input for archived plans and per-finding diagnostics."""
    passages: list[str] = Field(min_length=1, max_length=16)
    scope: Annotated[str, Field(min_length=1, max_length=160)] | Scope
    relation: (Literal["reported_cause", "definition", "source_assessment", "reported_context"]
               | Activity | Membership | SourcedEffect | WiderEffect)
    movement: Movement | SkipJsonSchema[QuotedMovement | ArchivedMovement] | None

    def evidence_movement(self):
        """An exact echo of the verified comparison choice supplies no parent quotation."""
        if (isinstance(self.scope, Comparison) and isinstance(self.movement, Movement)
                and self.movement.window == self.scope.option):
            # The original option stays in the submitted plan. The full event must
            # prove its own comparison without borrowing any dates from this ID.
            return self.movement.model_copy(update={"window": None})
        return self.movement

    def relation_for_copy(self):
        """Project one reader relation. Do not change the submitted declaration."""
        if self.movement is None:
            if self.relation == "reported_cause":
                raise ValueError("A directed cause needs its movement evidence")
            return self.relation
        if self.relation != "reported_cause" and not isinstance(self.relation, Activity):
            raise ValueError("This relation cannot carry a directed movement")
        return "reported_cause"


class DirectedDriver(Driver):
    relation: Literal["reported_cause"]
    movement: Movement


class OtherDriver(Driver):
    relation: (Literal["definition", "source_assessment", "reported_context"]
               | Activity | Membership | SourcedEffect | WiderEffect)
    movement: None


class BasisDriver(Subject):
    """A complete series has one stated basis and no change of its own."""
    passages: list[str] = Field(min_length=1, max_length=1)
    scope: Background
    relation: SeriesBasis
    movement: None

    def relation_for_copy(self):
        return self.relation


class VerifiedPlan(dict):
    """Resolved movements by driver index, plus the qualification's physical table proof."""
    component: TableComponent | None = None

    def __init__(self):
        super().__init__()
        self.periods: list[PeriodOption] = []
        self.quotations: list[Quotation] = []


class ExhibitPlan(Closed):
    judgment: Question
    qualification: Limit
    # Reload typed basis records, but do not advertise a new choice on the legacy wire.
    drivers: list[DirectedDriver | OtherDriver | SkipJsonSchema[BasisDriver] | SkipJsonSchema[Driver]] = Field(
        max_length=4)

    def citations(self):
        return dict.fromkeys(key for statement in [self.judgment, self.qualification, *self.drivers]
                             for key in statement.passages)

    def reader_subject(self, driver):
        pair = self.qualification.contrast
        name = getattr(driver.movement, "source_subject", None)
        if pair and not pair.joint_name and name and keys(name) == keys(pair.item):
            return pair.item
        return driver.subject

    def offset_target(self, index):
        """Only the author's explicit, same-scope effect can identify a parent comparison."""
        driver = self.drivers[index]
        if not isinstance(driver.movement, Movement) or driver.relation != "reported_cause":
            return None
        targets = [(item.subject, item.relation.source_link) for item in self.drivers[index+1:]
                   if isinstance(item.relation, SourcedEffect) and item.relation.kind == "partly_offsets"
                   and item.relation.component_driver == index+1 and item.scope == driver.scope
                   and item.relation.passage == driver.movement.passage
                   and item.relation.passage in item.passages]
        return targets[0] if len(targets) == 1 else None

    def writing_data(self, verified):
        data = self.model_dump()
        if edge := getattr(verified, "component", None):
            data["qualification"]["table_component"] = dict(
                item=edge.item_name, total=edge.group_name, item_row=edge.item_row, total_row=edge.total_row)
        data["drivers"] = {}
        for i, driver in enumerate(self.drivers, 1):
            locked = driver.model_dump()
            if isinstance(verified, VerifiedPlan):
                period = verified.periods[i-1]
                locked["scope"] = period.label
                locked["scope_kind"] = period.kind
            if driver.movement:
                locked["subject"] = self.reader_subject(driver)
                locked["relation"] = driver.relation_for_copy()
                locked["movement"] = verified[i-1].writing_data(driver.movement)
                allowed = get_args(_copy_type(driver).model_fields["form"].annotation)
                locked["forms"] = {
                    key: dict(opening=prefix + effect, links=links) for key, (prefix, effect, links)
                    in forms(locked["subject"], driver.movement.direction).items() if key in allowed}
                if isinstance(driver.movement, Movement):
                    sizes = graph_length_options(driver.movement.graph, locked["forms"])
                    if sizes:
                        locked["copy_lengths"] = sizes
            data["drivers"][f"driver_{i}"] = locked
        return data


def _proofs(source, statement):
    from .exhibit_facts import _proofs
    if len(set(statement.passages)) != len(statement.passages) or any(k not in source for k in statement.passages):
        raise ValueError("Unknown or duplicate original passage")
    return tuple(_proofs(source, statement.passages))


def _literal(source, statement, passage, phrase):
    if (passage not in statement.passages or not keys(phrase)
            or not list(occurrences(source[passage].text, keys(phrase)))):
        raise ValueError("Missing literal evidence in the statement's own passage")


def validate_plan(plan, source, options, coordinates, observations, pages, *, issued=None):
    """All selected pages must pass this barrier before the wording request."""
    if isinstance(plan, SubmittedPlan):
        plan = plan.ordered()
    for field in (plan.judgment, plan.qualification):
        _proofs(source, field)
    source.citations(plan.judgment.passages + plan.qualification.passages)
    limit = plan.qualification
    verified = VerifiedPlan()
    if pair := limit.contrast:
        _literal(source, limit, pair.group_passage, pair.group)
        _literal(source, limit, pair.item_passage, pair.item)
        item_proof = source[pair.item_passage].text
        joint = list(occurrences(item_proof, keys(pair.group)))
        separate = any(not any(group.start <= item.start < group.end for group in joint)
                       for item in occurrences(item_proof, keys(pair.item)))
        if (limit.role != "scope_limit" or keys(pair.group) == keys(pair.item)
                or not separate
                or not list(occurrences(limit.subject, keys(pair.item)))):
            raise ValueError("Invalid joint and individual subject roles")
        if not pair.joint_name:
            verified.component = bind_component(pair, source, coordinates, observations, pages)
    catalog = PeriodCatalog.build(options, coordinates)
    if issued is not None and issued != catalog:
        raise ValueError("The displayed period menu changed during authorship")
    if not isinstance(plan, GeneratedExhibitPlan) and any(not isinstance(d.scope, str) for d in plan.drivers):
        # A stored typed choice cannot opt back in to legacy graph or relation shapes.
        GeneratedExhibitPlan.model_validate(plan.model_dump())
    for i, driver in enumerate(plan.drivers):
        try:
            refs = _proofs(source, driver)
            relation = driver.relation_for_copy()
            period = catalog.select(driver.scope)
            check_period_groups(period.label, period.groups, observations, pages)
            verified.periods.append(period)
            if isinstance(relation, SeriesBasis):
                if period.kind != "context" or len(refs) != 1 or driver.movement is not None:
                    raise ValueError("A series basis cannot express a comparative movement")
                verify_basis(driver, refs[0], coordinates, observations, pages)
            if isinstance(relation, str) and relation != "reported_cause" and period.kind == "comparison":
                raise ValueError("A context or definition cannot carry a comparison")
            if (relation == "reported_cause" or isinstance(relation, Activity)) and period.kind == "context":
                raise ValueError("A cause needs an observed period")
            if driver.movement:
                owner = Fact(Role.SOURCE, 0, 0, "", refs, subject=driver.subject, relation=relation,
                             scope=period.label, passage_ids=tuple(driver.passages))
                activity = driver.relation if isinstance(driver.relation, Activity) else None
                verified[i] = resolve_movement(owner, driver.evidence_movement(), coordinates, observations, pages,
                                                activity=activity, offset_target=plan.offset_target(i))
                if edge := verified.component:
                    movement = verified[i]
                    selected = {c.observation for c in edge.cells}
                    names_item = keys(movement.causal.subject.text) == keys(edge.item_name)
                    path = {level.observation for level in movement.levels} or set(movement.rows)
                    if names_item or selected.intersection(path):
                        if (not names_item or not selected.issuperset(path)
                                or keys(plan.reader_subject(driver)) != keys(edge.item_name)):
                            raise ValueError("A component movement must belong to the displayed detail row")
            if isinstance(relation, WiderEffect):
                if type(relation.component_driver) is not int or not 1 <= relation.component_driver <= i:
                    raise ValueError("An effect requires an earlier component")
                part = plan.drivers[relation.component_driver-1]
                if verified.periods[relation.component_driver-1] != period or isinstance(part.relation, WiderEffect):
                    raise ValueError("A wider effect needs its own same-period component")
                component = plan.reader_subject(part)
                if keys(driver.subject) in (keys(component), keys(part.subject)):
                    raise ValueError("A wider effect must name a different subject from its component")
                if isinstance(relation, Membership):
                    _literal(source, part, relation.component_passage, relation.source_component)
                    for phrase in (relation.source_whole, relation.source_link, relation.source_component):
                        _literal(source, driver, relation.passage, phrase)
                if isinstance(relation, (Membership, SourcedEffect)):
                    verify_effect_link(driver, refs, component, verified.get(relation.component_driver - 1))
            if isinstance(relation, Activity):
                from .operating_evidence import check_activity_plan
                if relation.passage not in driver.passages:
                    raise ValueError("relation.passage must belong to this driver")
                for field in ("source_subject", "source_activity", "timing"):
                    try:
                        _literal(source, driver, relation.passage, getattr(relation, field))
                    except ValueError as exc:
                        raise ValueError(f"relation.{field} has no literal match in {relation.passage}") from exc
                ref = refs[driver.passages.index(relation.passage)]
                check_activity_plan(driver, ref, period.label, coordinates, observations)
        except ValueError as exc:
            raise ValueError(f"drivers[{i}]: {exc}") from exc
    return verified


class Text(FullWording):
    link: Link | ReferenceLink


class QuestionText(Text):
    body: str = Field(min_length=1, max_length=870, description=(
        "One short, direct question testing a single issue. Prefer a modal verb, a named "
        "subject and one concrete test, e.g. 'Can staff cover weekend demand?' with "
        "arguments []. End there. Leave surrounding activities, change nouns, historical "
        "trends, amounts, time spans and targets to the supporting evidence."))


class LimitationText(Text):
    body: str = Field(min_length=1, max_length=870, description=(
        "One specific limitation, uncertainty or source condition. State only what this "
        "evidence supports. The caption supplies the audit status. Omit it here. Keep "
        "measured changes, numbers, date ranges and explanations "
        "out of this field and its subject. For example, 'Site attendance alone cannot "
        "establish whether each participant completed training.'"))


class TestCopy(Closed):
    wording: QuestionText
    arguments: list[ResourceUse | SubjectPredicate | Argument] = Field(max_length=8)


class LimitCopy(Closed):
    wording: LimitationText
    modifiers: list[Modifier | ScopedDurationLimit | DurationLimit | ExcludedMeasure] = Field(max_length=4)


class ActivityCopy(Closed):
    wording: Text
    activity: str


class MembershipCopy(Closed):
    wording: Text
    predicate: str


def _copy_type(driver):
    movement = driver.movement
    if isinstance(movement, Movement):
        if keys(driver.subject) not in (keys(movement.source_subject), keys(movement.display_subject)):
            return NamedGraphCopy
        return GraphCopy
    if movement:
        return CauseCopy
    if isinstance(driver.relation, Activity):
        return ActivityCopy
    return MembershipCopy if isinstance(driver.relation, Membership) else Text


def driver_types(plan):
    return {f"driver_{i}": _copy_type(d) for i, d in enumerate(plan.drivers, 1)}


def _schema(name, fields):
    return create_model(name, __base__=Closed, **{key: (field, ...) for key, field in fields.items()})


class DirectedChange(DirectedDriver):
    scope: DatedScope


class TimedActivity(OtherDriver):
    scope: DatedScope
    relation: Activity


class Description(OtherDriver):
    scope: Background | SinglePeriod
    relation: Literal["definition", "source_assessment", "reported_context"]


class RelatedEffect(OtherDriver):
    scope: Scope
    relation: Membership | SourcedEffect | WiderEffect


class GeneratedExhibitPlan(ExhibitPlan):
    """The scope choices available on each route depend on the claim's role."""
    drivers: list[DirectedChange | TimedActivity | Description | RelatedEffect | BasisDriver] = Field(max_length=4)


IndependentDriver = DirectedChange | TimedActivity | Description


class DependentEffect(Subject):
    """An effect can belong only to the component in its own group."""
    passages: list[str] = Field(min_length=1, max_length=16)
    scope: Scope
    relation: EffectLink | MemberLink
    movement: None


class ComponentGroup(Closed):
    component: IndependentDriver
    effects: list[DependentEffect] = Field(min_length=1, max_length=3)


class SubmittedPlan(Closed):
    """Fresh authors declare ownership by containment, never by guessing a position."""
    judgment: Question
    qualification: Limit
    drivers: list[IndependentDriver | ComponentGroup | BasisDriver] = Field(max_length=4)

    @field_validator("drivers")
    @classmethod
    def count_statements(cls, drivers):
        if len(drivers) + sum(len(d.effects) for d in drivers if isinstance(d, ComponentGroup)) > 4:
            raise ValueError("At most four drivers including all wider effects")
        return drivers

    def citations(self):
        return self.ordered().citations()

    def ordered(self) -> GeneratedExhibitPlan:
        """Number a separate plan in submitted order. Keep every supplied scope and citation."""
        drivers = []
        for entry in self.drivers:
            if not isinstance(entry, ComponentGroup):
                drivers.append(entry)
                continue
            drivers.append(entry.component)
            position = len(drivers)
            for effect in entry.effects:
                data = effect.model_dump()
                data["relation"]["component_driver"] = position
                drivers.append(RelatedEffect.model_validate(data))
        return GeneratedExhibitPlan(judgment=self.judgment, qualification=self.qualification, drivers=drivers)


class QuotedPlan(Closed):
    """A quotation has no author-supplied direction, comparison or causal interpretation."""
    judgment: Question
    qualification: Limit
    drivers: SentenceSelection

    def citations(self):
        return dict.fromkeys(self.judgment.passages + self.qualification.passages)

    def bind(self, menu):
        if any(key not in menu for key in self.drivers.sentence_ids):
            raise ValueError("Unknown original sentence ID")
        plan = GeneratedExhibitPlan(judgment=self.judgment, qualification=self.qualification, drivers=[])
        return plan, [menu[key] for key in self.drivers.sentence_ids]


def plan_schema(order, *, fresh=False, quotations=None, passages=None):
    """Keep topic citations and verbatim sentence choices in disjoint namespaces."""
    from adaptive_document_agent.services.llm.native_schema import inspect_schema

    refs = tuple(order)
    if not fresh:
        return _schema("SelectedExhibitFacts", {ref: ExhibitPlan for ref in refs})

    def build(key=None):
        topics = {}
        if key is not None:
            for name, base in (("judgment", Question), ("qualification", Limit)):
                topic = create_model("Cited" + base.__name__, __base__=base,
                    passages=(list[key], Field(min_length=1, max_length=8,
                        description="Paragraph IDs from original_passages only. No sentence suffix.")))
                topics[name] = (topic, ...)
        page = create_model("CitedPlan", __base__=SubmittedPlan, **topics) if topics else SubmittedPlan
        if quotations:
            quoted = create_model("VerbatimPlan", __base__=QuotedPlan,
                                  drivers=(selection_schema(quotations), ...), **topics)
            page = quoted | page
        return _schema("SelectedExhibitFacts", {ref: page for ref in refs})

    if not passages or not quotations:
        return build()
    # Never remove options to fit provider enum limits. The original span
    # lookup below still verifies membership, uniqueness and actual evidence.
    if len(passages) <= 1000:
        schema = build(TypeAliasType("ExhibitParagraph", Literal[tuple(passages)]))
        if not inspect_schema(schema.model_json_schema()).needs_compact_choices:
            return schema
    return build(Annotated[str, Field(pattern=r"^p[0-9]+\.[0-9]+$")])


def wording_schema(plans, *, drivers_only=False):
    fields = {} if drivers_only else dict(judgment=TestCopy, qualification=LimitCopy)
    return _schema("SelectedExhibitWording", {
        ref: _schema(f"Wording_{ref}", {**fields, **driver_types(plan)})
        for ref, plan in plans.items()})


def _contrast(visible, pair):
    """Only a separately marked constituent outside the joint name is the limitation's subject."""
    groups = list(occurrences(visible.body, keys(pair.group)))
    if len(groups) != 1 or visible.link != "name" or keys(visible.mention) != keys(pair.item):
        raise ValueError("Missing joint disclosure or separate subject")
    group, = groups
    hits = [i for i in visible.positions() if i >= group.end or i + len(visible.mention) <= group.start]
    if len(hits) != 1:
        raise ValueError(f"Expected one individual subject outside the joint disclosure, found {len(hits)}")
    pos, = hits
    if not pair.joint_name:
        from adaptive_document_agent.services.component_membership import check_membership_order
        whole_first = group.end <= pos
        bridge = visible.body[group.end:pos] if whole_first else visible.body[pos+len(visible.mention):group.start]
        check_membership_order(bridge, whole_first=whole_first)
    return Wording(before=visible.body[:pos], mention=visible.mention,
                   after=visible.body[pos + len(visible.mention):], link="name").model_dump()


class Authorship(Closed):
    """Stored and replayed with both wire responses. The projected declaration is checked independently."""
    plan: ExhibitPlan
    wording: dict
    periods: list[PeriodOption] | None = Field(default=None, exclude_if=lambda value: value is None)
    quotations: list[Quotation] = Field(default_factory=list, max_length=2, exclude_if=lambda value: not value)

    @classmethod
    def bound(cls, plan, wording, verified):
        typed = any(not isinstance(d.scope, str) for d in plan.drivers)
        return cls(plan=plan, wording=wording, periods=verified.periods if typed else None,
                   quotations=verified.quotations)

    def _labels(self):
        drivers = self.plan.drivers
        if self.periods is None:
            if any(not isinstance(d.scope, str) for d in drivers):
                raise ValueError("Missing verified period selections")
            return [archived_label(d.scope) for d in drivers]
        if not drivers or any(d.scope != p.selection for d, p in zip(drivers, self.periods, strict=True)):
            raise ValueError("Changed verified period selection")
        return [p.label for p in self.periods]

    def project(self):
        copy = wording_schema({"page": self.plan}).model_validate({"page": self.wording}).page
        judgment = dict(**self.plan.judgment.model_dump(), **copy.judgment.model_dump())
        limit = self.plan.qualification
        qualification = dict(**limit.model_dump(exclude={"contrast"}), **copy.qualification.model_dump())
        if limit.contrast:
            qualification["wording"] = _contrast(copy.qualification.wording, limit.contrast)
        drivers = []
        for i, (driver, label) in enumerate(zip(self.plan.drivers, self._labels(), strict=True), 1):
            data = driver.model_dump(exclude={"movement"})
            data["scope"] = label
            visible = getattr(copy, f"driver_{i}")
            if driver.movement:
                fact = driver.movement
                if isinstance(visible, GraphCopy):
                    visible = visible.projected(fact)
                data["subject"] = self.plan.reader_subject(driver)
                data["relation"] = driver.relation_for_copy()
                lead, phrase = select_lead(data["subject"], fact.direction, visible)
                data["wording"] = dict(body=lead + visible.reason, mention=phrase, link=dict(
                    kind="change", passage=fact.passage, direction=fact.direction, source_subject=data["subject"]))
            elif isinstance(visible, (MembershipCopy, ActivityCopy)):
                data["wording"] = visible.wording.model_dump()
                data["relation"].update(visible.model_dump(exclude={"wording"}))
            else:
                if isinstance(driver.relation, SeriesBasis):
                    verify_basis_copy(driver, visible)
                    data["relation"] = "reported_context"
                if isinstance(driver.relation, SourcedEffect):
                    # The locator stays in the plan for revalidation on every compile.
                    data["relation"] = driver.relation.model_dump(include={"kind", "component_driver"})
                data["wording"] = visible.model_dump()
            drivers.append(data)
        return DeclaredExhibit.model_validate(dict(judgment=judgment, qualification=qualification, drivers=drivers))

    def verify(self, declaration, source, options, coordinates, observations, pages):
        verified = validate_plan(self.plan, source, options, coordinates, observations, pages)
        checked_quotations(self.quotations, self.plan, source, pages)
        verified.quotations = self.quotations
        if self.periods is not None and self.periods != verified.periods:
            raise ValueError("Stale verified period choices")
        if self.project() != declaration:
            raise ValueError("The declaration diverged from its verified facts or wording")
        return verified

    def movement(self, index):
        driver = self.plan.drivers[index]
        if driver.movement:
            activity = driver.relation if isinstance(driver.relation, Activity) else None
            schema = GraphCopy if isinstance(driver.movement, Movement) else CauseCopy
            return driver.evidence_movement(), schema.model_validate(self.wording[f"driver_{index+1}"]), activity
