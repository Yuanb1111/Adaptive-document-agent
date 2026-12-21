"""One choice per period meaning. Only displayed observations can issue a dated choice."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping

from pydantic import BaseModel, Field

from adaptive_document_agent.services.claim_facts import Role
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.utils.ids import stable_id

from .chart_driver_periods import CONTEXT


class Background(StrictStructuredOutput, frozen=True):
    kind: Literal["context"]


class SinglePeriod(StrictStructuredOutput, frozen=True):
    kind: Literal["single"]
    option: str = Field(min_length=1)


class Comparison(StrictStructuredOutput, frozen=True):
    kind: Literal["comparison"]
    option: str = Field(min_length=1)


DatedScope = SinglePeriod | Comparison
Scope = Background | DatedScope


def archived_label(scope: str) -> str:
    """The old packet exposed both a category key and its reader-facing caption."""
    return CONTEXT if scope == "context_only" else scope


class PeriodOption(BaseModel, frozen=True, extra="forbid"):
    """A reader label backed by complete alternative row groups on one exhibit."""
    kind: Literal["context", "single", "comparison"]
    label: str
    groups: tuple[tuple[str, ...], ...]

    @property
    def selection(self) -> Scope:
        if self.kind == "context":
            if self.groups or self.label != CONTEXT:
                raise ValueError("Undated context cannot contain an endpoint")
            return Background(kind="context")
        width = 1 if self.kind == "single" else 2
        if not self.groups or any(len(g) != width or len(set(g)) != width for g in self.groups):
            raise ValueError("Incomplete displayed period evidence")
        # Include entire ordered endpoint tuples. An unrelated exhibit cannot
        # supply these periods by offering the same formatted date labels.
        option = stable_id("p", self.kind, self.label, self.groups)
        if self.kind == "single":
            return SinglePeriod(kind="single", option=option)
        return Comparison(kind="comparison", option=option)


@dataclass(frozen=True)
class PeriodCatalog:
    by_selection: Mapping[Scope, PeriodOption]
    by_label: Mapping[str, PeriodOption]

    @classmethod
    def build(cls, options, coordinates):
        if options["context_only"] != CONTEXT:
            raise ValueError("Unknown undated scope")
        labels = {CONTEXT: PeriodOption(kind="context", label=CONTEXT, groups=())}
        singles = {}
        for kind, key, role in (("single", "single_periods", Role.OBSERVATION),
                                ("comparison", "comparisons", Role.COMPARISON)):
            for label in options[key]:
                records = coordinates.get(label)
                if (archived_label(label) in labels or not records
                        or any(f.role != role or f.scope != label or f.text != label for f in records)):
                    raise ValueError("Missing or ambiguous displayed period evidence")
                groups = tuple(sorted(f.rows for f in records))
                if len(groups) != len(set(groups)):
                    raise ValueError("Repeated period row evidence")
                entry = PeriodOption(kind=kind, label=label, groups=groups)
                if kind == "single":
                    for row, in groups:
                        if row in singles:
                            raise ValueError("A displayed row cannot supply different periods")
                        singles[row] = label
                else:
                    for start, end in groups:
                        if (start not in singles or end not in singles or singles[start] == singles[end]
                                or f"{singles[start]} to {singles[end]}" != label):
                            raise ValueError("Comparison endpoints do not match their displayed periods")
                labels[label] = entry
        selections = {item.selection: item for item in labels.values()}
        if len(labels) != len(selections):
            raise ValueError("Ambiguous displayed period option")
        return cls(MappingProxyType(selections), MappingProxyType(labels))

    def packet(self):
        return [dict(scope=scope.model_dump(), label=item.label) for scope, item in self.by_selection.items()]

    def select(self, scope: str | Scope) -> PeriodOption:
        choice = (self.by_label.get(archived_label(scope)) if isinstance(scope, str)
                  else self.by_selection.get(scope))
        if choice is None:
            raise ValueError("Missing displayed period evidence for the selected option")
        return choice


def fact_request(packet, periods):
    """Present only copyable scope objects on both first drafts and corrected pages."""
    result = dict(packet)
    menus = {ref: catalog.packet() for ref, catalog in periods.items()}
    if "findings" in packet:
        result["findings"] = {ref: dict(packet["findings"][ref], driver_periods=menu)
                              for ref, menu in menus.items()}
    elif "owners" in packet:
        result["owners"] = {ref: dict(owner, finding=dict(owner["finding"], driver_periods=menus[ref]))
                            for ref, owner in packet["owners"].items()}
    else:
        result["driver_periods"] = menus
    return result
