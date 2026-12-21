"""Evidence for a component cannot silently become proof about the whole."""
import copy
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.reported_source_context import qualified_source_statement, reported_source_components
from tests.test_exhibit_declarations import ENDPOINTS, OPTIONS, PAGES, example, parse, words


SOURCES = PAGES + [dict(page=7, text="Equipment donations helped the program reach more communities.")]


def linked():
    row = example()
    row["drivers"].append(dict(
        scope=OPTIONS["context_only"], subject="program reach",
        wording=words("The report says equipment donations also improved ", "program reach", "."),
        passages=["p7.1"], relation=dict(kind="contributes_to", component_driver=1)))
    return row


def compile_link(data):
    return compile_exhibit(parse(data), ExhibitPassages(SOURCES), OPTIONS, ENDPOINTS)


def test_wire_shape_and_distinct_subjects_and_proofs():
    schema = declared_schema("f1", OPTIONS)
    effect = schema.model_json_schema()["$defs"]["WiderEffect"]
    assert effect["additionalProperties"] is False
    assert set(effect["required"]) == {"kind", "component_driver"}
    data = linked()
    assert schema.model_validate(data).model_dump() == data
    facts = compile_link(data)
    a, b = facts.explanations
    assert (a.subject, a.relation, a.evidence[0].page) == ("equipment", "reported_context", 6)
    assert (b.subject, b.relation, b.evidence[0].page) == ("program reach", "contributes_to", 7)
    assert b.component_driver == 1 and "component_driver" not in a.record()
    assert b.evidence[0].text == SOURCES[-1]["text"]
    driver = facts.drivers[1]
    visible = "Independent test. " + qualified_source_statement(driver)
    rest, parts = reported_source_components(visible, driver.proof_quotes, declared=[driver])
    assert rest.strip() == "Independent test." and len(parts) == 1


@pytest.mark.parametrize("mutate", [
    lambda d: d.reverse(),
    lambda d: d[1].update(scope=OPTIONS["comparisons"][0]),
    lambda d: d[1].update(passages=[]),
    lambda d: d[1].update(passages=["p99.1"]),
    lambda d: d[1]["relation"].update(component_driver=0),
    lambda d: d[1]["relation"].update(component_driver=True),
    lambda d: d[1]["relation"].update(component_driver=2),
    lambda d: d[1]["relation"].update(component_driver=3),
    lambda d: d[1]["relation"].pop("component_driver"),
    lambda d: d[1]["relation"].update(kind="reported_cause"),
    lambda d: d[1].update(relation="contributes_to"),
    lambda d: d.append({**d[1], "relation":dict(kind="partly_offsets", component_driver=2)}),
])
def test_missing_proof_cross_scope_and_invalid_references_fail(mutate):
    data = linked()
    mutate(data["drivers"])
    with pytest.raises(ValueError):
        compile_link(data)


def test_restoration_checks_both_ends_of_link():
    facts = compile_link(linked())
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=facts.drivers)
    selection = NS(decisions=[NS(insight_id="i", reason=facts.decision.text, page=page)])
    context = dict(source_pages=SOURCES)
    assert restored_decisions(selection, record, context)["i"] == facts.bound_decision
    for index, changed in ((1, dict(component_driver=2)), (1, dict(relation="component_of")),
                           (0, dict(subject="program reach")), (1, dict(evidence=[]))):
        edited = copy.deepcopy(record)
        edited["fact_bindings"]["i"]["drivers"][index]["explanation"].update(changed)
        with pytest.raises(ValueError, match="Stale retained driver"):
            restored_decisions(selection, edited, context)


@pytest.mark.parametrize("words_after", [" by one percent.", " within one month.", " by two sites.", " by 3 units."])
def test_relation_does_not_exempt_quantities(words_after):
    data = linked()
    data["drivers"][1]["wording"]["after"] = words_after
    driver = compile_link(data).drivers[1]
    visible = "Independent test. " + qualified_source_statement(driver)
    rest, parts = reported_source_components(visible, driver.proof_quotes, declared=[driver])
    assert rest == visible and not parts
