"""Separate semantic decisions from reader copy. Neither phase may edit the other's fields."""
from typing import Annotated, Literal

from pydantic import Field, create_model, field_validator
from pydantic.json_schema import SkipJsonSchema

from adaptive_document_agent.services.claim_facts import Fact, Role, TableComponent
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput as Closed
from adaptive_document_agent.services.relation_spans import keys, occurrences

from .chart_driver_periods import check_period_groups
from .exhibit_scopes import Background, DatedScope, PeriodCatalog, PeriodOption, Scope, SinglePeriod, archived_label
from .exhibit_declarations import (
    Argument, DeclaredExhibit, DurationLimit, ExcludedMeasure, Modifier, ResourceUse,
    ScopedDurationLimit, SubjectPredicate, WiderEffect,
)
from .exhibit_causality import ArchivedMovement, Movement, QuotedMovement
from .exhibit_components import bind_component, total_label
from .exhibit_movement import CauseCopy, GraphCopy, forms, resolve_movement, select_lead
from .exhibit_wording import FullWording, Link, ReferenceLink, Wording


class Subject(Closed):
    subject: str = Field(min_length=1, max_length=200)
    passages: list[str] = Field(min_length=1, max_length=8)

    @field_validator("subject")
    @classmethod
    def meaningful(cls, subject):
        if subject != subject.strip() or not any(c.isalpha() for c in subject):
            raise ValueError("Expected a complete semantic subject")
        return subject


class Question(Subject):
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


class Limit(Subject):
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
               | Activity | Membership | WiderEffect)
    movement: Movement | SkipJsonSchema[QuotedMovement | ArchivedMovement] | None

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
    relation: Literal["definition", "source_assessment", "reported_context"] | Activity | Membership | WiderEffect
    movement: None


class VerifiedPlan(dict):
    """Resolved movements by driver index, plus the qualification's physical table proof."""
    component: TableComponent | None = None

    def __init__(self):
        super().__init__()
        self.periods: list[PeriodOption] = []


class ExhibitPlan(Closed):
    judgment: Question
    qualification: Limit
    drivers: list[DirectedDriver | OtherDriver | SkipJsonSchema[Driver]] = Field(max_length=4)

    def citations(self):
        return dict.fromkeys(key for statement in [self.judgment, self.qualification, *self.drivers]
                             for key in statement.passages)

    def reader_subject(self, driver):
        pair = self.qualification.contrast
        name = getattr(driver.movement, "source_subject", None)
        if pair and not pair.joint_name and name and keys(name) == keys(pair.item):
            return pair.item
        return driver.subject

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
                locked["forms"] = {
                    key: dict(opening=prefix + effect, links=links) for key, (prefix, effect, links)
                    in forms(locked["subject"], driver.movement.direction).items()}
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
            if isinstance(relation, str) and relation != "reported_cause" and period.kind == "comparison":
                raise ValueError("A context or definition cannot carry a comparison")
            if (relation == "reported_cause" or isinstance(relation, Activity)) and period.kind == "context":
                raise ValueError("A cause needs an observed period")
            if driver.movement:
                owner = Fact(Role.SOURCE, 0, 0, "", refs, subject=driver.subject, relation=relation,
                             scope=period.label, passage_ids=tuple(driver.passages))
                activity = driver.relation if isinstance(driver.relation, Activity) else None
                verified[i] = resolve_movement(owner, driver.movement, coordinates, observations, pages,
                                               activity=activity)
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
                if relation.component_driver > i:
                    raise ValueError("An effect requires an earlier component")
                part = plan.drivers[relation.component_driver-1]
                if verified.periods[relation.component_driver-1] != period or isinstance(part.relation, WiderEffect):
                    raise ValueError("A wider effect needs its own same-period component")
                if isinstance(relation, Membership):
                    _literal(source, part, relation.component_passage, relation.source_component)
                    for phrase in (relation.source_whole, relation.source_link, relation.source_component):
                        _literal(source, driver, relation.passage, phrase)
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


class TestCopy(Closed):
    wording: Text
    arguments: list[ResourceUse | SubjectPredicate | Argument] = Field(max_length=8)


class LimitCopy(Closed):
    wording: Text
    modifiers: list[Modifier | ScopedDurationLimit | DurationLimit | ExcludedMeasure] = Field(max_length=4)


class ActivityCopy(Closed):
    wording: Text
    activity: str


class MembershipCopy(Closed):
    wording: Text
    predicate: str


def driver_types(plan):
    return {f"driver_{i}": (GraphCopy if isinstance(d.movement, Movement) else
                            CauseCopy if d.movement else ActivityCopy if isinstance(d.relation, Activity)
                            else MembershipCopy if isinstance(d.relation, Membership) else Text)
            for i, d in enumerate(plan.drivers, 1)}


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
    relation: Membership | WiderEffect


class GeneratedExhibitPlan(ExhibitPlan):
    """The scope choices available on each route depend on the claim's role."""
    drivers: list[DirectedChange | TimedActivity | Description | RelatedEffect] = Field(max_length=4)


def plan_schema(order, *, fresh=False):
    page = GeneratedExhibitPlan if fresh else ExhibitPlan
    return _schema("SelectedExhibitFacts", {ref: page for ref in order})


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
        raise ValueError("Expected one individual subject outside the joint disclosure")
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

    @classmethod
    def bound(cls, plan, wording, verified):
        typed = any(not isinstance(d.scope, str) for d in plan.drivers)
        return cls(plan=plan, wording=wording, periods=verified.periods if typed else None)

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
                data["wording"] = visible.model_dump()
            drivers.append(data)
        return DeclaredExhibit.model_validate(dict(judgment=judgment, qualification=qualification, drivers=drivers))

    def verify(self, declaration, source, options, coordinates, observations, pages):
        verified = validate_plan(self.plan, source, options, coordinates, observations, pages)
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
            return driver.movement, schema.model_validate(self.wording[f"driver_{index+1}"]), activity
