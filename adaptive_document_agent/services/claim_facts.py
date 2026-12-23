"""Read-only fact spans shared by authoring, validation and publication.

The author chooses the meaning of each field. Bindings are compiled locally,
never supplied as a permission to bypass checks by a model or a source file.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum


class Role(str, Enum):
    DECISION = "decision"
    OBJECTIVE = "objective"
    MODIFIER = "source_modifier"
    LIMITATION = "limitation"
    SOURCE = "source_explanation"
    CONDITION = "source_condition"
    OBSERVATION = "observation"
    COMPARISON = "comparison"


@dataclass(frozen=True)
class Reference:
    page: int
    start: int
    end: int
    text: str
    # Original page for passage references, quote-relative for subspans.
    quote_index: int | None = None


@dataclass(frozen=True)
class ContinuedReference:
    """One interrupted quotation with two independently addressable physical ranges."""
    first: Reference
    second: Reference

    @property
    def text(self) -> str:
        return self.first.text + "\n" + self.second.text

    def portion(self, start: int, end: int) -> Reference | ContinuedReference:
        """Project a matched range back to the original pages, excluding the separator."""
        boundary = len(self.first.text)
        if not 0 <= start < end <= boundary + 1 + len(self.second.text) or start == boundary or end == boundary + 1:
            raise ValueError("Invalid bounds for a continued quotation")
        if end <= boundary:
            ref = self.first
        elif start > boundary:
            ref = self.second
            start, end = start - boundary - 1, end - boundary - 1
        else:
            return ContinuedReference(self.portion(start, boundary), self.portion(boundary + 1, end))
        return Reference(ref.page, ref.start + start, ref.start + end, ref.text[start:end])


@dataclass(frozen=True)
class Mention:
    """The author's chosen words in one Fact.text, never a direction exemption."""

    start: int
    end: int
    text: str
    link: str
    spelling: str


@dataclass(frozen=True)
class WordingSpan:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class ChangeEndpoint:
    observation: str
    period: str
    raw: str
    value: float
    source_name: Reference
    source_period: Reference
    source_amount: Reference | None


@dataclass(frozen=True)
class SeriesInterval:
    """A complete reported list and the inclusive interval explained by one source event."""
    source: Reference
    levels: tuple[ChangeEndpoint, ...]
    first: int
    last: int
    qualifiers: tuple[Reference, ...]
    preceding: Reference | None = None

    @property
    def selected(self) -> tuple[ChangeEndpoint, ...]:
        return self.levels[self.first:self.last + 1]


@dataclass(frozen=True)
class ActivityBinding:
    """Supplementary evidence in a retained directed operating attribution."""
    passage: str
    display_subject: str
    source_subject: str
    source_activity: str
    timing: str
    activity_span: Reference
    periods: tuple[Reference, ...]


@dataclass(frozen=True)
class CausalStep:
    """An original linking expression and the reason immediately governed by it."""
    link: Reference
    reason: Reference | ContinuedReference
    direction: str | None = None
    measure: Reference | None = None


@dataclass(frozen=True)
class CauseBranch:
    """The role describes an edge to its parent, not the sign of this node's measure."""
    node: int
    parent: int
    role: str
    link: Reference
    reason: Reference | ContinuedReference
    direction: str | None = None
    measure: Reference | None = None


@dataclass(frozen=True)
class CausalGraph:
    """Root 0 is the separately verified dated change. All other nodes are evidence."""
    branches: tuple[CauseBranch, ...]
    selected: int
    origin: str = "legacy"

    def path(self, node):
        index = {branch.node: branch for branch in self.branches}
        path = []
        while node:
            if node not in index or len(path) >= len(index):
                raise ValueError("Disconnected or cyclic causal evidence")
            branch = index[node]
            path.append(branch)
            node = branch.parent
        return tuple(reversed(path))


@dataclass(frozen=True)
class ComparisonSubject:
    """A literal reader noun and its table witnesses. Keep distinct rows independently addressable."""
    noun: Reference
    page: int
    table_id: str
    display_row: int
    named_row: int | None
    cells: tuple["TableCell", ...]
    named_cells: tuple["TableCell", ...]


@dataclass(frozen=True)
class DetailComparison:
    """Positive detailed presentation of the same two signed totals."""
    page: int
    table_id: str
    total_row: int
    cells: tuple["TableCell", ...]


@dataclass(frozen=True)
class OffsetContext:
    """A separately named outcome, its contributors and the subsequent counterweight."""
    subject: str
    link: Reference
    comparison: Reference
    contributors: Reference
    offset: Reference
    delta: Reference
    start: ChangeEndpoint
    end: ChangeEndpoint
    table_id: str
    parent_row: int
    component_row: int


@dataclass(frozen=True)
class AttributionProof:
    """Source roles and the immutable start of a reader-facing causal statement."""
    display_subject: str
    connector: Reference
    anchor: Reference | ContinuedReference
    window: Reference | None
    lead: str
    form: str
    link: str
    emphasis: str
    excerpt: Reference | ContinuedReference
    source_subject: str | None
    activity: ActivityBinding | None = None
    via: tuple[Reference, ...] = ()
    steps: tuple[CausalStep, ...] = ()
    passages: tuple[str, ...] = ()
    graph: CausalGraph | None = None
    declared_graph: str | None = None
    graph_copy: str | None = None
    series: SeriesInterval | None = None
    comparison_subject: ComparisonSubject | None = None
    offset_context: OffsetContext | None = None
    details: DetailComparison | None = None


@dataclass(frozen=True)
class EventRow:
    """Physical table evidence cited beside an independently dated source statement."""
    header: Reference
    unit: Reference
    row: Reference
    cell: Reference


@dataclass(frozen=True)
class ReportedPeriod:
    """One disclosed observation. No reconstructed or implicit starting point."""
    endpoint: ChangeEndpoint
    basis: str
    closing: str | None
    table: str | None
    row: int | None
    column: int | None
    evidence_row: EventRow | None = None


@dataclass(frozen=True)
class SingleChange:
    subject: str
    visible: Mention
    passage: str
    direction: str
    source_direction: Reference
    source_comparison: Reference
    source_cause: Reference | ContinuedReference
    period: ReportedPeriod
    attribution: AttributionProof


@dataclass(frozen=True)
class ChangeEvidence:
    """A named series and its directed, source-attributed change."""
    subject: str
    visible: Mention
    passage: str
    direction: str
    source_direction: Reference
    source_comparison: Reference
    source_cause: Reference
    source_delta: Reference | None
    start: ChangeEndpoint
    end: ChangeEndpoint
    intermediate: tuple[ChangeEndpoint, ...] = ()
    attribution: AttributionProof | None = None


@dataclass(frozen=True)
class DecisionComparison:
    """Two distinct roles in an authored prospective comparison, never a historical interval."""
    subject: str
    display_subject: str
    tested: Mention
    benchmark: Mention
    tested_period: WordingSpan
    benchmark_period: WordingSpan
    operator: WordingSpan
    direction: str
    passage: str
    source_name: Reference


@dataclass(frozen=True)
class SubjectReference:
    """One visible reference, its named antecedent and the source of its own assertion."""
    subject: str
    role: str
    relation: str
    visible: Mention
    antecedent_role: str
    antecedent_subject: str
    antecedent: Mention
    antecedent_passage: str
    antecedent_names: tuple[Reference, ...]
    passage: str
    source_name: Reference
    source_form: Reference
    predicate: WordingSpan
    source_predicate: Reference


@dataclass(frozen=True)
class OperatingEvidence:
    """The display owns the comparison. A single original statement owns the reason."""
    financial_scope: str
    attributed_scope: str
    passage: str
    sentence: Reference
    source_subject: Reference
    source_activity: Reference
    source_time: Reference
    activity: WordingSpan
    timing: WordingSpan


@dataclass(frozen=True)
class ResourceUseEvidence:
    """The resource is the decision subject. The activity is the object of its proposed use."""
    passage: str
    subject_resource: WordingSpan
    action: WordingSpan
    purpose: WordingSpan
    sentence: Reference
    source_resource: Reference
    source_purpose: Reference
    source_term: Reference


@dataclass(frozen=True)
class DurationEvidence:
    """A named condition applies to this subject via the same term and recipient."""
    passage: str
    qualification_role: str
    subject_name: WordingSpan
    source_recipient: Reference
    source_condition: Reference
    source_count: Reference
    source_subject: Reference
    repeated_name: Reference | None
    repeated_recipient: Reference | None


@dataclass(frozen=True)
class ExclusionEvidence:
    """The citation establishes the basis. The excluded concept is an analytical boundary."""
    passage: str
    subject: str
    mention: Mention
    basis: WordingSpan
    predicate: WordingSpan
    excluded: WordingSpan
    source_subject: Reference
    source_basis: Reference


@dataclass(frozen=True)
class MembershipEvidence:
    """Both names originate in a single relationship passage of the wider driver."""
    passage: str
    component_passage: str
    component_subject: str
    component_mention: Mention
    whole_subject: str
    whole_mention: Mention
    component_proof: Reference
    source_component: Reference
    source_whole: Reference
    source_link: Reference
    component: WordingSpan
    determiner: WordingSpan
    predicate: WordingSpan


@dataclass(frozen=True)
class TableCell:
    observation: str
    column: int
    period: str
    raw: str
    total_raw: str | None
    value: float
    unit: str | None
    scale: float | None
    currency: str | None


@dataclass(frozen=True)
class NumberedSubject:
    """One complete printed row, owned by the decision and its primary observations."""
    table_id: str
    row: int
    source: Reference
    cells: tuple[TableCell, ...]


@dataclass(frozen=True)
class TableComponent:
    table_id: str
    item_name: str
    group_name: str
    section_row: int | None  # None only for a verified whole-table total.
    item_row: int
    total_row: int
    block: Reference
    item: Reference
    total: Reference
    cells: tuple[TableCell, ...]


@dataclass(frozen=True)
class Fact:
    role: Role
    start: int
    end: int
    text: str
    evidence: tuple[Reference, ...] = ()
    scope: str = ""
    rows: tuple[str, ...] = ()
    subject: str = ""
    relation: str = ""
    mention: Mention | None = None
    component_driver: int | None = None
    operating: OperatingEvidence | None = None
    # Mention belongs to the owning statement. The predicate gives the
    # literal context. Only start:end names the change word or limit count.
    predicate: WordingSpan | None = None
    resource_use: ResourceUseEvidence | None = None
    duration: DurationEvidence | None = None
    # Rebuilt in declaration order from the field's own verified references.
    # Never persist a second, potentially inconsistent copy of this index.
    passage_ids: tuple[str, ...] = ()
    exclusion: ExclusionEvidence | None = None
    membership: MembershipEvidence | None = None
    subject_reference: SubjectReference | None = None
    comparison: DecisionComparison | None = None
    change: ChangeEvidence | SingleChange | None = None
    table_component: TableComponent | None = None
    numbered_subject: NumberedSubject | None = None

    def record(self):
        data = {**asdict(self), "role": self.role.value}
        if self.numbered_subject is None:
            data.pop("numbered_subject")
        else:
            data["numbered_subject"]["cells"] = list(data["numbered_subject"]["cells"])
        if self.table_component is None:
            data.pop("table_component")
        else:
            data["table_component"]["cells"] = list(data["table_component"]["cells"])
        if self.mention is None:
            data.pop("mention")
        if self.comparison is None:
            data.pop("comparison")
        if self.change is None:
            data.pop("change")
        else:
            if self.change.attribution is None:
                data["change"].pop("attribution")
            else:
                proof = data["change"]["attribution"]
                if proof["offset_context"] is None:
                    proof.pop("offset_context")
                if proof["details"]:
                    proof["details"]["cells"] = list(proof["details"]["cells"])
                else:
                    proof.pop("details")
                if proof["comparison_subject"]:
                    for key in ("cells", "named_cells"):
                        proof["comparison_subject"][key] = list(proof["comparison_subject"][key])
                else:
                    proof.pop("comparison_subject")
                if proof["series"]:
                    for key in ("levels", "qualifiers"):
                        proof["series"][key] = list(proof["series"][key])
                else:
                    proof.pop("series")
                if proof["graph"]:
                    proof["graph"]["branches"] = list(proof["graph"]["branches"])
                else:
                    proof.pop("graph")
                if proof["declared_graph"] is None:
                    proof.pop("declared_graph")
                    proof.pop("graph_copy")
                for key in ("steps", "passages"):
                    if proof[key]:
                        proof[key] = list(proof[key])
                    else:
                        proof.pop(key)
                if not proof["activity"]:
                    proof.pop("activity")
                else:
                    proof["activity"]["periods"] = list(proof["activity"]["periods"])
                if proof["via"]:
                    proof["via"] = list(proof["via"])
                else:
                    proof.pop("via")
            if isinstance(self.change, SingleChange) and not self.change.period.evidence_row:
                data["change"]["period"].pop("evidence_row")
            if isinstance(self.change, ChangeEvidence):
                if self.change.intermediate:
                    data["change"]["intermediate"] = list(data["change"]["intermediate"])
                else:
                    data["change"].pop("intermediate")
        if self.component_driver is None:
            data.pop("component_driver")
        if self.operating is None:
            data.pop("operating")
        if self.predicate is None:
            data.pop("predicate")
        if self.resource_use is None:
            data.pop("resource_use")
        if self.duration is None:
            data.pop("duration")
        if self.exclusion is None:
            data.pop("exclusion")
        if self.membership is None:
            data.pop("membership")
        if self.subject_reference is None:
            data.pop("subject_reference")
        else:
            edge = data["subject_reference"]
            edge["antecedent_names"] = list(edge["antecedent_names"])
        data.pop("passage_ids")
        return data

    def owns(self, key: str, proof: Reference) -> bool:
        """The original field controls the correspondence between IDs and physical spans."""
        return (len(self.passage_ids) == len(self.evidence) and self.passage_ids.count(key) == 1
                and self.evidence[self.passage_ids.index(key)] == proof)

    def validate_resource_use(self, decision: Fact) -> None:
        """Check the stored edge against its own original text, without inferring the role again."""
        use = self.resource_use
        anchor = decision.mention
        if (not use or not use.passage or self.predicate or self.role != Role.OBJECTIVE
                or self.relation != "resource_use" or decision.role != Role.DECISION
                or decision.relation not in {"feasibility_test", "risk_test", "decision_criterion"}
                or self.scope != decision.relation or not decision.subject or self.subject != decision.subject
                or not anchor or self.mention != anchor or len(self.evidence) != 1
                or not decision.owns(use.passage, self.evidence[0])):
            raise ValueError("Invalid resource use owner")
        action, purpose = use.action, use.purpose
        if (not 0 <= anchor.start < anchor.end <= action.start < action.end <= purpose.start
                <= self.start < self.end <= purpose.end <= len(decision.text)
                or not self.text.isalpha() or not action.text.strip() or self.text == purpose.text
                or decision.text[action.end:purpose.start].strip()
                or decision.text[purpose.end:].strip().rstrip(".?!。？！")
                or any(decision.text[s.start:s.end] != s.text for s in (anchor, action, purpose, self))):
            raise ValueError("Stale resource use wording")

        def contains(parent, part):
            return (part.page == parent.page and parent.start <= part.start < part.end <= parent.end
                    and parent.text[part.start-parent.start:part.end-parent.start] == part.text)

        def spelling(text):
            return " ".join(text.split()).casefold()

        resource, activity = use.source_resource, use.source_purpose
        name = use.subject_resource
        if (not 0 <= name.start < name.end <= len(decision.subject)
                or decision.subject[name.start:name.end] != name.text
                or spelling(name.text) != spelling(resource.text)
                or (anchor.link == "name" and name.text != decision.subject
                    and spelling(name.text) != spelling(anchor.text))):
            raise ValueError("Stale resource subject binding")
        if (not contains(self.evidence[0], use.sentence) or not contains(use.sentence, resource)
                or not contains(use.sentence, activity)
                or not contains(activity, use.source_term) or activity == use.source_term
                or use.source_term.text.casefold() != self.text.casefold()
                or (resource.start < activity.end and activity.start < resource.end)):
            raise ValueError("Stale resource use proof")

    def validate_predicate(self, decision: Fact) -> None:
        """Resolve a declared edge against the original decision, never a caption or another field."""
        subject, context = decision.mention, self.predicate
        if (decision.role != Role.DECISION or self.role != Role.OBJECTIVE
                or not subject or not context or self.mention != subject
                or not decision.subject or self.subject != decision.subject
                or self.relation not in {"hypothetical_input", "intended_outcome", "proposed_activity"}
                or len(self.evidence) != 1 or self.evidence[0] not in decision.evidence
                or not 0 <= subject.start < subject.end <= len(decision.text)
                or decision.text[subject.start:subject.end] != subject.text
                or not 0 <= context.start <= self.start < self.end <= context.end <= len(decision.text)
                or context.start < subject.end and subject.start < context.end
                or decision.text[context.start:context.end] != context.text
                or decision.text[self.start:self.end] != self.text):
            raise ValueError("Invalid subject or predicate binding")


@dataclass(frozen=True)
class BoundNarrative:
    """Keep field-local subjects and proofs alongside the composed term offsets."""

    text: str
    arguments: tuple[Fact, ...]
    modifiers: tuple[Fact, ...] = ()
    statements: tuple[Fact, ...] = ()
    # Local to the qualification, never to captions or the decision.
    limits: tuple[Fact, ...] = ()
    # Literal and reader-facing renderings, rebuilt from current rows at page validation.
    numbered_captions: tuple[tuple[str, ...], ...] = ()

    @classmethod
    def compose(cls, decision: Fact, limitation: Fact, arguments, modifiers, limits=()):
        return cls(decision.text + " " + limitation.text, arguments, modifiers, (decision, limitation), limits)

    def matches(self, message: str) -> bool:
        return message == self.text or message.startswith(self.text + " ")

    def sections(self, message: str):
        """Return original offsets. Captions never inherit an authored subject or its proof."""
        if not self.statements or not self.matches(message):
            yield 0, message, None
            return
        if " ".join(f.text for f in self.statements) != self.text:
            raise ValueError("Stale authored narrative")
        offset = 0
        for role, fact in zip((Role.DECISION, Role.LIMITATION), self.statements, strict=True):
            if fact.comparison:
                from .decision_comparisons import validate_comparison
                validate_comparison(fact, self.arguments)
            if fact.subject_reference:
                from .subject_references import validate_reference
                validate_reference(fact, self.statements[:1] if role == Role.LIMITATION else ())
            anchor = fact.mention
            if (fact.role != role or fact.start != 0 or fact.end != len(fact.text)
                    or not fact.subject or not fact.relation or not fact.evidence
                    or not anchor or not 0 <= anchor.start < anchor.end <= fact.end
                    or fact.text[anchor.start:anchor.end] != anchor.text
                    or any(p.page < 1 or p.start < 0 or not p.text or p.end - p.start != len(p.text)
                           for p in fact.evidence)):
                raise ValueError("Stale or unsupported statement binding")
            yield offset, fact.text, fact
            offset += fact.end + 1
        if offset < len(message):
            yield offset, message[offset:], None

    def direction_view(self, message: str) -> str:
        if not self.matches(message):
            return message
        owner = self.statements[0] if self.statements else None
        if owner and self.text != " ".join(f.text for f in self.statements):
            raise ValueError("Stale authored narrative")
        stop = 0
        for arg in sorted(self.arguments, key=lambda a: a.start):
            if (not arg.evidence or arg.role != Role.OBJECTIVE or arg.start < stop
                    or arg.end > (len(owner.text) if owner else len(self.text))
                    or owner and any(ref not in owner.evidence for ref in arg.evidence)):
                raise ValueError("Invalid decision argument binding")
            if arg.resource_use or arg.relation == "resource_use":
                if owner is None:
                    raise ValueError("Missing resource use owner")
                arg.validate_resource_use(owner)
            elif arg.predicate or arg.mention:
                if not owner:
                    raise ValueError("Missing predicate owner")
                arg.validate_predicate(owner)
            stop = arg.end
        view = validation_view(message, self.arguments, Role.OBJECTIVE)
        if owner and owner.comparison:
            from .decision_comparisons import validate_comparison
            validate_comparison(owner, self.arguments)
            # Only this predicate compares prospective operands. Keep both
            # subjects and all other clauses visible to the numeric checks.
            op = owner.comparison.operator
            view = view[:op.start] + "x" * (op.end - op.start) + view[op.end:]
        return validation_view(view, self.modifiers, Role.MODIFIER)


@dataclass(frozen=True)
class Token:
    value: str
    start: int
    end: int


def tokens(text: str) -> list[Token]:
    """Casefold keys only. All coordinates refer to the original Unicode text."""
    result = []
    i = 0
    while i < len(text):
        j = i + 1
        if text[i].isalnum():
            while j < len(text) and text[j].isalnum():
                j += 1
        if not text[i].isspace() or text[i] == "\n":
            result.append(Token(text[i:j].casefold(), i, j))
        i = j
    return result


def validation_view(text: str, facts: tuple[Fact, ...], role: Role) -> str:
    """Separate one bound role for one check. Never edit or shorten the copy."""
    if role not in (Role.CONDITION, Role.OBJECTIVE, Role.MODIFIER):
        raise ValueError("A measured or attributed claim cannot be removed from validation")
    view = list(text)
    for fact in facts:
        if fact.role != role:
            continue
        if (not 0 <= fact.start < fact.end <= len(text)
                or text[fact.start:fact.end] != fact.text
                or role in (Role.CONDITION, Role.MODIFIER) and not fact.evidence):
            raise ValueError("Stale or unsupported fact span")
        view[fact.start:fact.end] = "x" * (fact.end - fact.start)
    return "".join(view)
