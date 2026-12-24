"""Compile authored exhibit fields into facts before composing any slide text."""
from dataclasses import dataclass, replace

from adaptive_document_agent.services.claim_facts import BoundNarrative, Fact, Reference, Role
from adaptive_document_agent.services.source_condition_facts import source_conditions
from adaptive_document_agent.validation.decision_purpose import objective_facts

from .chart_decision_context import driver_copy
from .chart_driver_periods import check_driver_period, unbound_comparison
from .exhibit_declarations import ComponentMembership, DeclaredExhibit, OperatingCause, WiderEffect, bind_statements
from .exhibit_wording import bind_wording
from .exhibit_changes import bind_change, needs_change
from .exhibit_plan import Authorship
from .exhibit_movement import bind_movement
from .change_evidence import check_separate_causes


@dataclass(frozen=True)
class ExhibitFacts:
    decision: Fact
    limitation: Fact
    objectives: tuple[Fact, ...]
    proofs: tuple
    drivers: tuple
    explanations: tuple[Fact, ...]
    conditions: tuple[tuple[Fact, ...], ...]
    coordinates: dict
    declaration: DeclaredExhibit | None = None
    modifiers: tuple[Fact, ...] = ()
    qualification_limits: tuple[Fact, ...] = ()
    authorship: Authorship | None = None

    @property
    def bound_decision(self):
        if self.declaration:
            return BoundNarrative.compose(self.decision, self.limitation, self.objectives, self.modifiers,
                                          self.qualification_limits)
        return BoundNarrative(self.narrative, self.objectives, self.modifiers)

    @property
    def narrative(self):
        return self.decision.text + " " + self.limitation.text

    def record(self):
        # Keep the row tuples separate. Two parallel series sharing a period
        # label are not one series with interchangeable endpoints.
        return dict(**({"authorship": self.authorship.model_dump(mode="json")} if self.authorship else {}),
                    declaration=self.declaration.model_dump(mode="json") if self.declaration else None,
                    judgment=self.decision.record(), qualification=self.limitation.record(),
                    objectives=[fact.record() for fact in self.objectives],
                    modifiers=[fact.record() for fact in self.modifiers],
                    qualification_limits=[fact.record() for fact in self.qualification_limits],
                    drivers=[dict(explanation=source.record(),
                                  conditions=[c.record() for c in conditions])
                             for source, conditions in zip(self.explanations, self.conditions, strict=True)],
                    periods={label: [fact.record() for fact in options]
                             for label, options in self.coordinates.items()})


def _proofs(source, keys):
    for key in dict.fromkeys(keys):
        page, start, end = source._locate(key)
        original = source.pages[page][start:end]
        if (not original or start < 0 or end > len(source.pages[page])
                or key in source and (source[key].page != page or source[key].text != original)):
            raise ValueError("Invalid original passage coordinates")
        yield Reference(page, start, end, original)


def bind_driver(row, source, options, attribution, coordinates, observations, *, earlier=(), statements=(), pages=(),
                movement=None, offset_target=None):
    if any(key not in source for key in row.passages):
        raise ValueError("Use the exact original passage IDs for each source driver.")
    cited = [source[key] for key in dict.fromkeys(row.passages)]
    refs = tuple(_proofs(source, row.passages))
    topic = None
    if attribution and (projected := attribution.projected()) is not attribution:
        attribution = projected
        row = row.model_copy(update={"description": attribution.text})
        if not attribution.wording.before and attribution.wording.after.startswith(" — "):
            topic = attribution.wording.mention
    driver = driver_copy(row, cited, source.pages)
    driver._display_topic = topic
    relation = attribution.relation if attribution else ""
    if isinstance(relation, OperatingCause):
        relation = "reported_cause"
    link = relation if isinstance(relation, WiderEffect) else None
    explanation = Fact(Role.SOURCE, 0, len(driver.description), driver.description,
                       refs, scope=driver.scope,
                       subject=attribution.subject if attribution else "",
                       relation=link.kind if link else relation,
                       component_driver=link.component_driver if link else None,
                       passage_ids=tuple(dict.fromkeys(row.passages)))
    if movement:
        plan, wording, activity = movement
        explanation = bind_movement(explanation, plan, coordinates, observations, pages, wording, activity=activity,
                                    offset_target=offset_target)
    elif attribution and needs_change(attribution):
        explanation = bind_change(explanation, attribution.wording, coordinates, observations, pages)
    elif attribution:
        explanation = bind_wording(explanation, attribution.wording, earlier=statements)
    # Check against the exact, unpacked references owned by this statement.
    explanation = check_driver_period(row, options, quotes=cited, pages=source.pages,
        explanation=explanation, statement=attribution, coordinates=coordinates, observations=observations)
    if link and link.kind == "component_of" and 1 <= link.component_driver <= len(earlier):
        from adaptive_document_agent.services.component_membership import membership
        part = earlier[link.component_driver - 1]
        explicit = link if isinstance(link, ComponentMembership) else None
        if edge := membership(explanation, part, explicit):
            explanation = replace(explanation, membership=edge)
        elif explicit:
            raise ValueError("Missing or conflicting membership predicate, component or original relation")
    if explanation.operating:
        # The chart keeps both cells. Do not print the baseline as part of
        # a quotation that only attributes the movement at its end date.
        driver = driver.model_copy(update={"scope": explanation.operating.attributed_scope})
    if attribution:
        driver._source_fact = explanation
    return driver, explanation, source_conditions(driver.description, driver.proof_quotes)


def period_facts(options, endpoints):
    coordinates = {}
    for role, labels, width in ((Role.OBSERVATION, options["single_periods"], 1),
                                (Role.COMPARISON, options["comparisons"], 2)):
        for label in labels:
            groups = endpoints.get(label)
            if not groups or any(len(set(group)) != width or len(group) != width for group in groups):
                raise ValueError(f"Missing or ambiguous {role.value} evidence for {label}")
            coordinates[label] = tuple(Fact(role, 0, len(label), label, scope=label, rows=tuple(group))
                                       for group in groups)
    return coordinates


def compile_exhibit(item, source, options, endpoints, *, observations=None, pages=(), primary=()):
    """Only the model's selected passages and Python's validated row groups can bind."""
    problems = []
    coordinates = period_facts(options, endpoints)
    try:
        proofs = tuple(source.citations(item.passages))
        evidence = tuple(_proofs(source, item.passages))
    except ValueError as exc:
        raise ValueError(f"passages: {exc}") from exc

    declaration = item.declaration
    authorship = getattr(item, "authorship", None)
    verified = authorship.verify(declaration, source, options, coordinates, observations, pages) if authorship else None
    if verified is not None and verified.quotations:
        proofs = tuple(source.citations([*item.passages, *(q.passage for q in verified.quotations)]))
    if declaration:
        expected = declaration.copy_fields()
        if (any(getattr(item, k) != expected[k] for k in ("judgment", "qualification", "passages"))
                or [d.model_dump() for d in item.drivers] != expected["drivers"]):
            raise ValueError("The authored text or proof changed after declaration")
        decision, limitation, bound = bind_statements(declaration, source)
        if authorship and primary:
            from .exhibit_subject import bind_numbered_subject
            decision = bind_numbered_subject(decision, primary, observations, pages)
        if verified is not None and verified.component:
            limitation = replace(limitation, table_component=verified.component)
        if decision.comparison:
            from .comparison_rows import bind_comparison_rows
            ids = {oid for groups in endpoints.values() for group in groups for oid in group}
            decision = bind_comparison_rows(decision, observations, ids)
        objectives = bound.arguments
    else:
        # Old, unstructured drafts never acquire a writer-declared role.
        for field in ("judgment", "qualification"):
            if issue := unbound_comparison(getattr(item, field)):
                problems.append(f"{field}: {issue}")
        decision = Fact(Role.DECISION, 0, len(item.judgment), item.judgment, evidence)
        limitation = Fact(Role.LIMITATION, 0, len(item.qualification), item.qualification, evidence)
        objectives = objective_facts(item.judgment)
    drivers, explanations, conditions = [], [], []
    for index, row in enumerate(item.drivers):
        try:
            attribution = declaration.drivers[index] if declaration else None
            driver, explanation, terms = bind_driver(row, source, options, attribution, coordinates, observations,
                                                      movement=authorship.movement(index) if authorship else None,
                                                      offset_target=authorship.plan.offset_target(index) if authorship else None,
                                                      earlier=explanations, statements=(decision, limitation), pages=pages)
            if driver.scope != options["context_only"] and driver.scope not in coordinates:
                raise ValueError("Driver scope has no displayed row evidence")
            explanations.append(explanation)
            conditions.append(terms)
            drivers.append(driver)
        except ValueError as exc:
            problems.append(f"drivers[{index}]: {exc}")
    if problems:
        raise ValueError(" ".join(problems))
    check_separate_causes(explanations)
    return ExhibitFacts(decision, limitation, objectives, proofs, tuple(drivers),
                        tuple(explanations), tuple(conditions), coordinates, declaration,
                        bound.modifiers if declaration else (), bound.limits if declaration else (), authorship)
