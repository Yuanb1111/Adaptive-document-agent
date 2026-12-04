"""Re-author only overlong chart driver descriptions against their original source packet."""
import json

from pydantic import ConfigDict, ValidationError, create_model

from adaptive_document_agent.services.llm.structured import unique_json_object
from .chart_decision_context import SourceDriver
from .prompting import untrusted_document_message


def complete_exhibit_copy(gateway, messages, schema, token_limits):
    from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
    from .presentation_budget_output import complete_budget_output
    try:
        return complete_budget_output(gateway, messages, schema, {}, audit_key='output_attempts',
                                      token_limits=token_limits, stage='presentation')
    except LLMStructuredOutputError as exc:
        repaired = repair_driver_descriptions(exc, schema, gateway, messages)
        if repaired is None:
            raise
        return repaired


def repair_driver_descriptions(error, schema, gateway, messages):
    usage = error.response.usage
    if not usage or usage.finish_reason != 'stop':
        return None
    try:
        candidate = json.loads(error.response.text, object_pairs_hook=unique_json_object)
    except (TypeError, ValueError):
        return None
    if not isinstance(candidate, dict) or candidate.keys() != schema.model_fields.keys():
        return None
    try:
        schema.model_validate(candidate)
    except ValidationError as exc:
        failures = exc.errors(include_url=False, include_input=False)
    else:
        return None

    edits = {}
    for failure in failures:
        path = failure['loc']
        if (failure['type'] != 'string_too_long' or len(path) != 4 or path[1] != 'drivers'
                or not isinstance(path[2], int) or path[3] != 'description'):
            return None
        edits[f'edit_{len(edits) + 1}'] = (path[0], path[2])

    fields = {key: (str, SourceDriver.model_fields['description']) for key in edits}
    replacements = create_model('ExhibitDriverDescriptions', __config__=ConfigDict(extra='forbid'), **fields)
    packet = {key: dict(finding=ref, driver=candidate[ref]['drivers'][index],
                        previous_characters=len(candidate[ref]['drivers'][index]['description']))
              for key, (ref, index) in edits.items()}
    reply = gateway.generate_structured([*messages, dict(role='user', content=
        'Return a concise replacement description for each named edit. Use its original source passages. '
        'Aim for 200–350 characters. The hard maximum is 600 characters, including spaces. '
        'Retain the scope, direction, attribution, causes and material qualifications. For each '
        'historical directional claim preserve the exact metric and both period endpoints. The chart and '
        'linked original passages carry the measurements. The finding, references and other text are fixed.'),
        untrusted_document_message(json.dumps(packet, ensure_ascii=False))],
        replacements, stage='presentation', allow_repair=False, max_tokens=6500)
    for key, (ref, index) in edits.items():
        candidate[ref]['drivers'][index]['description'] = getattr(reply, key)
    return schema.model_validate(candidate)
