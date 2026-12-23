"""Order dependent choices after the evidence used to make them."""
from pydantic import ConfigDict


def choose_last(field: str) -> ConfigDict:
    """Order the writer's schema without changing stored values or making fields optional."""
    def order(schema):
        properties = schema["properties"]
        properties[field] = properties.pop(field)
        required = schema["required"]
        required.append(required.pop(required.index(field)))

    return ConfigDict(json_schema_extra=order)
