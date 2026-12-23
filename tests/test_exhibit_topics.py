"""Evidence must be chosen before a topic or a reason is named."""
from copy import deepcopy
import json
import re
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.exhibit_author import planned_exhibits
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan, plan_schema
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError
from tests.test_exhibit_component_groups import compiled, group, run
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_plan import scoped
from tests.test_exhibit_scopes import descriptive


@pytest.mark.parametrize("fresh", [False, True])
def test_evidence_before_dependent_choices_keeps_all_required_fields(fresh):
    schema = plan_schema(["a", "b"], fresh=fresh).wire_schema()
    assert "wording" not in json.dumps(schema)
    definitions = schema["$defs"]
    for name, last in (("Question", "subject"), ("Limit", "subject"),
                       ("GraphDeclaration", "selected"), ("Movement", "anchor")):
        d = definitions[name]
        assert d["additionalProperties"] is False
        assert list(d["properties"]) == d["required"]
        assert d["required"][-1] == last
    for name in ("Question", "Limit"):
        topic = definitions[name]["properties"]["subject"]
        assert (topic["minLength"], topic["maxLength"]) == (1, 200)
        assert "noun phrase" in topic["description"]
        assert "passages" in definitions[name]["required"]
    assert "contrast" in definitions["Limit"]["required"]
    assert "measure" in definitions["Movement"]["properties"]["anchor"]["description"]


@pytest.mark.parametrize("field", ["judgment", "qualification"])
@pytest.mark.parametrize("label", [
    "水", "L", "L’année scolaire (1er cycle)", "防汛与排水工程（第一期）", "R&D / FY2020–FY2022",
    "U.S.", "Upper basin; Lower basin", "Project  grants", "水" * 199, "A" * 200,
])
def test_subject_values_are_not_normalized_or_shortened(field, label):
    plan = scoped(descriptive())[3]
    plan[field]["subject"] = label
    schema = plan_schema(["a"], fresh=True)
    definition = "Limit" if field == "qualification" else "Question"
    pattern = schema.wire_schema()["$defs"][definition]["properties"]["subject"]["pattern"]
    assert re.fullmatch(pattern, label)
    submitted = schema.model_validate_json(json.dumps({"a": plan})).a
    assert submitted.model_dump() == submitted.ordered().model_dump() == plan
    assert ExhibitPlan.model_validate_json(submitted.ordered().model_dump_json()).model_dump() == plan


@pytest.mark.parametrize("field", ["judgment", "qualification"])
@pytest.mark.parametrize("bad", [
    "", " ", "\tlabel", " label", "label ", "label\n", "label\u3000", "label\u00a0", "one\r\ntwo",
    "A" * 199 + " ", "A" * 201, "000000", "Ⅲ", "…", "Label...", "未完…", "Project grants,",
    "Year:", "A;", "数量，", "费用、", None, 123, ["An issue"],
])
def test_invalid_subjects_fail_at_the_exact_field_on_both_read_paths(field, bad):
    plan = scoped(descriptive())[3]
    plan[field]["subject"] = bad
    for fresh in (False, True):
        with pytest.raises(ValidationError) as caught:
            plan_schema(["a"], fresh=fresh).model_validate({"a": plan})
        error, = caught.value.errors()
        assert error["loc"] == ("a", field, "subject")
        assert error["input"] == bad


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("field", ["judgment", "qualification"])
def test_a_padded_full_length_topic_stops_the_entire_request_without_repair(native, field):
    source, catalog, evidence, plan, copy = scoped(descriptive())
    bad = deepcopy(plan)
    bad[field]["subject"] = "A" * 197 + "i. "
    batch = dict(a=plan, b=bad)
    untouched = deepcopy(batch)
    schema = plan_schema(["a", "b"], fresh=True)
    for name in ("Limit", "Question"):
        spec = schema.wire_schema()["$defs"][name]["properties"]["subject"]
        assert not re.fullmatch(spec["pattern"], bad[field]["subject"])
    gateway = strict_gateway(batch, dict(a=copy, b=copy))
    evidence.endpoints["b"] = deepcopy(evidence.endpoints["a"])
    catalog = dict(a=catalog, b=deepcopy(catalog))
    with (patch.object(LLMGateway, "replays_responses", False),
          patch.object(gateway, "supports_strict_schema", return_value=native),
          pytest.raises(LLMStructuredOutputError)):
        planned_exhibits(gateway, ["a", "b"], {}, catalog, source, evidence,
                         dict(findings=catalog), (), ())
    assert batch == untouched
    assert len(gateway.usage) == len(gateway.client.calls) == 1
    assert gateway.validation_failure["validation"] == "request"
    detail, = gateway.validation_failure["fields"]
    assert list(detail["loc"]) == ["b", field, "subject"]
    assert len(gateway.client.responses) == 1


@pytest.mark.parametrize("native", [True, False])
def test_grounded_topics_and_selected_reason_remain_fixed_through_compilation(native):
    case = group()
    raw = deepcopy(case[3])
    page, locked = run(case, native)
    for field in ("judgment", "qualification"):
        assert locked["facts"][field] == raw[field]
        for key in raw[field]["passages"]:
            assert locked["original_passages"][key] == case[0][key].text
    assert raw == case[3]
    restored = type(page).model_validate_json(page.model_dump_json())
    record = compiled(case, restored).record()
    assert record == compiled(case, page).record()
    assert record["authorship"]["plan"]["drivers"][0] == raw["drivers"][0]["component"]
