"""Local checks on the native structured-output subset. No model or document access.

https://developers.openai.com/api/docs/guides/structured-outputs#supported-schemas
Count definitions once for size limits, but follow their references for nesting.
"""
from dataclasses import dataclass

from .exceptions import LLMConfigurationError


@dataclass(frozen=True)
class SchemaSize:
    properties: int
    levels: int
    enum_values: int
    name_characters: int
    longest_large_enum: int

    @property
    def needs_compact_choices(self):
        return (self.enum_values > 1000 or self.name_characters > 120_000
                or self.longest_large_enum > 15_000)

    def require_capacity(self):
        if self.properties > 5000 or self.levels > 10 or self.needs_compact_choices:
            # Report counts only. Field names and values can be document-derived.
            raise LLMConfigurationError(f"Native output schema exceeds supported capacity: {self!r}")


_UNSUPPORTED = frozenset({"oneOf", "allOf", "not", "dependentRequired", "dependentSchemas",
                          "if", "then", "else"})


def inspect_schema(schema: dict) -> SchemaSize:
    """Validate the shape without modifying it. Return a size for request planning."""
    if schema.get("type") != "object" or "anyOf" in schema:
        raise LLMConfigurationError("Native output requires an object at the root.")
    definitions = schema.get("$defs", {})
    targets = {"#": schema, **{"#/$defs/" + k: v for k, v in definitions.items()}}
    properties = enum_values = largest = 0
    characters = sum(map(len, definitions))

    def children(node):
        yield from node.get("properties", {}).values()
        yield from node.get("anyOf", ())
        if "items" in node:
            yield node["items"]

    def count(node):
        nonlocal properties, characters, enum_values, largest
        if not isinstance(node, dict):
            raise LLMConfigurationError("Expected a native schema object.")
        if "$ref" in node:
            if len(node) != 1:
                raise LLMConfigurationError("Native output schema has a non-isolated $ref.")
            if not isinstance(node["$ref"], str) or node["$ref"] not in targets:
                raise LLMConfigurationError("Native output schema contains an unresolved reference.")
            return
        if unsupported := _UNSUPPORTED.intersection(node):
            raise LLMConfigurationError(f"Unsupported native schema keyword: {min(unsupported)}")
        props = node.get("properties", {})
        if node.get("type") == "object" or "properties" in node:
            if node.get("additionalProperties") is not False or set(node.get("required", [])) != set(props):
                raise LLMConfigurationError("Native output requires a closed object with all keys required.")
        properties += len(props)
        values = node.get("enum", ())
        enum_values += len(values)
        width = sum(len(x) for x in values if isinstance(x, str))
        characters += sum(map(len, props)) + width
        if isinstance(node.get("const"), str):
            characters += len(node["const"])
        if len(values) > 250:
            largest = max(largest, width)
        for child in children(node):
            count(child)

    for node in targets.values():
        count(node)

    # A recursive edge refers to an existing definition. Do not expand it
    # indefinitely. Siblings can still add depth after a recursive edge.
    def levels(node, active):
        if "$ref" in node:
            ref = node["$ref"]
            return 0 if ref in active else levels(targets[ref], active | {ref})
        step = int(node.get("type") in ("object", "array"))
        return step + max((levels(child, active) for child in children(node)), default=0)

    return SchemaSize(properties, levels(schema, {"#"}), enum_values, characters, largest)
