"""Regression of prospective comparison roles and separately attributed observed changes."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_wording import FullWording
from adaptive_document_agent.agent.reported_source_context import QualifiedSourceCopy
from adaptive_document_agent.agent.retained_page_sources import _check_reference_sources
from tests.test_exhibit_declarations import OPTIONS, ENDPOINTS, ROWS, example, parse


def inputs(*, link="name", mode="legacy", direction="decrease", forward="fall below"):
    d = example()
    d["qualification"]["modifiers"] = []
    term = forward.split()[-1]
    pred = f"{forward} the latest annual available hours"
    d["judgment"].update(
        subject="Available hours", passages=["p5.1"],
        wording=dict(body=f"Will the next annual available hours {pred}?", mention="available hours", link=link),
        arguments=[dict(owner="judgment", predicate=pred, term=term, role="intended_outcome", passage="p5.1")])
    explicit = dict(kind="change", direction=direction, passage="p7.1", source_subject="available hours")
    wording = dict(body=f"The center attributes the {direction} primarily to volunteer schedules.",
                   mention={"legacy":"Available hours "+direction, "short":direction}.get(mode, "the "+direction),
                   link={"legacy":"paraphrase", "explicit":explicit}.get(mode, "reference"))
    d["drivers"] = [dict(scope="FY2019 to FY2020", subject="Available hours", relation="reported_cause",
                         passages=["p7.1"], wording=wording)]
    verb = "increased" if direction == "increase" else "decreased"
    pages = [dict(page=5, text="Our available hours vary by season."),
             dict(page=6, text="The outreach expansion program uses donated equipment."),
             dict(page=7, text=f"Available hours {verb} from FY2019 to FY2020 due to volunteer schedules.")]
    return d, pages


def compile_case(d, pages, *, rows=ROWS, endpoints=ENDPOINTS):
    return compile_exhibit(parse(d), ExhibitPassages(pages), OPTIONS, endpoints,
                           observations={o.id:o for o in rows})


def restore(facts, pages, rows=ROWS):
    saved = json.loads(json.dumps(dict(fact_bindings={"x":facts.record()}, driver_periods={"x":OPTIONS})))
    copies = [QualifiedSourceCopy.model_validate_json(item.model_dump_json()) for item in facts.drivers]
    page = NS(message=facts.narrative, all_context_evidence=list(facts.proofs), source_context=copies, companion_ids=[])
    sel = NS(decisions=[NS(insight_id="x", reason=facts.decision.text, page=page)])
    display = NS(observations=rows, document=NS(pages=[])), [r.id for r in rows]

    def reload():
        return restored_decisions(sel, saved, dict(source_pages=pages), displays={"x":display})["x"]
    return saved["fact_bindings"]["x"], page, reload


@pytest.mark.parametrize("link", ["name", "paraphrase"])
@pytest.mark.parametrize("forward,expected", [
    ("fall below", "decrease"), ("rise above", "increase"), ("remain below", "decrease"), ("exceed", "increase")])
def test_same_name_and_independent_comparison_and_reported_directions(link, forward, expected):
    variants = []
    for mode in ("legacy", "short", "literal", "explicit"):
        d, pages = inputs(link=link, mode=mode, forward=forward)
        before = deepcopy(d)
        facts = compile_case(d, pages)
        assert facts.record()["declaration"] == d == before
        decision = facts.decision
        edge = decision.comparison
        assert edge.tested == decision.mention and edge.tested.text == edge.benchmark.text == "available hours"
        assert edge.tested.end < edge.operator.start < edge.operator.end < edge.benchmark.start
        assert (edge.direction, edge.operator.text) == (expected, forward)
        assert edge.tested_period.text == "next annual" and edge.benchmark_period.text == "latest annual"
        assert pages[0]["text"][edge.source_name.start:edge.source_name.end] == edge.source_name.text
        message = facts.narrative + " Available hours increased."
        op = edge.operator
        assert facts.bound_decision.direction_view(message) == message[:op.start] + "x"*len(forward) + message[op.end:]
        driver, = facts.explanations
        event = driver.change
        assert event.direction == "decrease" and event.visible.text == "the decrease"
        assert event.start.observation == ROWS[0].id and event.end.observation == ROWS[1].id
        assert event.start.raw == ROWS[0].raw_value and event.end.raw == ROWS[1].raw_value
        assert event.source_direction.text == "decreased"
        assert driver.scope == event.start.period + " to " + event.end.period
        for span in (event.source_direction, event.source_comparison, event.source_cause,
                     event.start.source_period, event.end.source_period, event.start.source_name):
            assert span.page == 7 and pages[-1]["text"][span.start:span.end] == span.text
        _, page, reload = restore(facts, pages)
        assert reload() == facts.bound_decision
        assert page.source_context[0]._source_fact == driver
        variants.append((facts.bound_decision, driver))
    assert all(pair == variants[0] for pair in variants)


@pytest.mark.parametrize("before,after", [
    ("the latest annual", "the latest interim"), ("next", "last"), ("latest", "next"),
    ("fall below", "rise below"), ("fall below", "did not fall below"),
    ("latest annual available hours", "latest annual donated supplies"),
    ("latest annual", "latest annual private"), ("next annual", "next annual private"),
    ("fall below", "and booked hours fall below"), ("the next", "the reported"),
    ("Will", "Did"), ("?", " and available hours?"), ("?", " and bookings fell?"),
    ("the latest", "the previous FY2023"), ("?", " on an unrelated basis?")])
def test_reject_missing_or_mixed_operands_and_extra_claims(before, after):
    d, pages = inputs()
    j = d["judgment"]
    for field, key in ((j["wording"], "body"), (j["arguments"][0], "predicate")):
        field[key] = field[key].replace(before, after)
    with pytest.raises(ValueError):
        compile_case(d, pages)


@pytest.mark.parametrize("mutation", [
    lambda j: j.update(arguments=[]),
    lambda j: j["arguments"].append(j["arguments"][0]),
    lambda j: j["wording"].update(link="aspect"),
    lambda j: j.update(subject="Booked hours"),
    lambda j: j["arguments"][0].update(predicate="fall below"),
    lambda j: j["arguments"][0].update(role="hypothetical_input"),
    lambda j: j["arguments"][0].update(passage="p6.1"),
    lambda j: j["arguments"][0].update(term="annual"),
    lambda j: j.update(passages=["p6.1"])])
def test_two_occurrences_require_local_authored_predicate(mutation):
    d, pages = inputs()
    mutation(d["judgment"])
    with pytest.raises(ValueError):
        compile_case(d, pages)


@pytest.mark.parametrize("mode", ["legacy", "explicit", "literal"])
@pytest.mark.parametrize("mutation", [
    lambda q: q.update(scope="FY2019"),
    lambda q: q.update(scope="the reported measure"),
    lambda q: q.update(relation="reported_context"),
    lambda q: q.update(subject="Booked hours"),
    lambda q: q.update(passages=["p5.1"]),
    lambda q: q["wording"].update(mention="volunteer schedules"),
    lambda q: q["wording"].update(mention="Booked hours decrease"),
    lambda q: q["wording"].update(body="The center attributes the increase primarily to volunteer schedules."),
    lambda q: q["wording"].update(body="The center attributes the decrease in fees to volunteer schedules."),
    lambda q: q["wording"].update(body="The center does not attribute the decrease to volunteer schedules."),
    lambda q: q["wording"].update(body="The center attributes the decrease to factory orders."),
    lambda q: q["wording"].update(body="The center attributes the decrease and the increase to volunteer schedules."),
    lambda q: q["wording"].update(body="The center attributes the other decrease to volunteer schedules.")])
def test_change_cannot_borrow_another_cause_subject_or_direction(mode, mutation):
    d, pages = inputs(mode=mode)
    mutation(d["drivers"][0])
    with pytest.raises(ValueError):
        compile_case(d, pages)


@pytest.mark.parametrize("field,bad", [
    ("passage", "p5.1"), ("direction", "increase"), ("source_subject", "Hours")])
def test_invalid_explicit_relation_never_downgrades_to_a_literal(field, bad):
    d, pages = inputs(mode="explicit")
    d["drivers"][0]["wording"]["link"][field] = bad
    with pytest.raises(ValueError):
        compile_case(d, pages)


@pytest.mark.parametrize("source", [
    "Booked hours decreased from FY2019 to FY2020 due to volunteer schedules.",
    "Private available hours decreased from FY2019 to FY2020 due to volunteer schedules.",
    "Available hours increased from FY2019 to FY2020 due to volunteer schedules.",
    "Available hours did not decrease from FY2019 to FY2020 due to volunteer schedules.",
    "Available hours decreased from FY2020 to FY2019 due to volunteer schedules.",
    "Available hours decreased from FY2018 to FY2020 due to volunteer schedules.",
    "Available hours decreased from FY2019 to FY2020. Fees fell due to volunteer schedules.",
    "Available hours decreased from FY2019 to FY2020. This increase was due to volunteer schedules.",
    "Available hours decreased from FY2019 to FY2020 due to refunds. A volunteer changed schedules.",
    "Available hours decreased from FY2019 to FY2020 due to volunteer schedules. "*2])
def test_only_a_local_original_change_and_cause_can_support_ellipsis(source):
    d, pages = inputs()
    pages[-1]["text"] = source
    with pytest.raises(ValueError):
        compile_case(d, pages)


@pytest.mark.parametrize("new", [410, 420])
def test_even_agreeing_source_and_prose_cannot_override_the_actual_values(new):
    d, pages = inputs()
    changed = [ROWS[0], ROWS[1].model_copy(update=dict(value=new, raw_value=str(new)))]
    with pytest.raises(ValueError, match="direction"):
        compile_case(d, pages, rows=changed)


def test_same_dates_do_not_grant_ownership_of_a_second_series():
    d, pages = inputs()
    endpoints = deepcopy(ENDPOINTS)
    endpoints["FY2019 to FY2020"] *= 2
    with pytest.raises(ValueError, match="exactly one"):
        compile_case(d, pages, endpoints=endpoints)


@pytest.mark.parametrize("key", ["tested", "benchmark", "operator", "tested_period", "benchmark_period", "source_name"])
def test_reload_compares_every_stored_operand_and_proof(key):
    d, pages = inputs()
    saved, _, reload = restore(compile_case(d, pages), pages)
    saved["judgment"]["comparison"][key]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        reload()


@pytest.mark.parametrize("key", ["direction", "passage", "source_comparison", "visible", "source_direction",
                                 "source_cause", "start", "end"])
def test_reload_recomputes_each_change_from_originals_and_current_rows(key):
    d, pages = inputs()
    saved, _, reload = restore(compile_case(d, pages), pages)
    saved["drivers"][0]["explanation"]["change"][key] = "tampered"
    with pytest.raises(ValueError, match="Stale"):
        reload()


def test_publication_keeps_both_citations_and_rechecks_modified_rows():
    d, pages = inputs()
    facts = compile_case(d, pages)
    _, page, reload = restore(facts, pages)
    bound = reload()
    original = [NS(page_number=p["page"], text=p["text"]) for p in pages]
    observations = {o.id:o for o in ROWS}
    driver = page.source_context[0]
    _check_reference_sources(page, bound, original)
    validate_published_change(driver, facts.coordinates, observations, original)
    with pytest.raises(ValueError, match="source passage"):
        _check_reference_sources(page, bound, original[1:])
    with pytest.raises(ValueError, match="evidence"):
        validate_published_change(driver, facts.coordinates, observations, original[:-1])
    altered = ROWS[1].model_copy(update=dict(value=500, raw_value="500"))
    with pytest.raises(ValueError, match="direction"):
        validate_published_change(driver, facts.coordinates, {**observations, altered.id:altered}, original)
    with pytest.raises(ValueError, match="owner"):
        validate_published_change(driver.model_copy(update={"scope":"FY2019"}), facts.coordinates, observations, original)
    changed = replace(facts.decision, comparison=replace(facts.decision.comparison, direction="increase"))
    with pytest.raises(ValueError, match="Stale"):
        replace(bound, statements=(changed, facts.limitation)).direction_view(bound.text)


def test_schema_and_unbound_api_require_the_actual_change_proof():
    d, _ = inputs(mode="explicit")
    schema = declared_schema("x", OPTIONS).model_json_schema()["$defs"]["ChangeLink"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(d["drivers"][0]["wording"]["link"])
    with pytest.raises(ValueError, match="antecedent"):
        FullWording.model_validate(d["drivers"][0]["wording"]).bind("Available hours", "unused")


def monetary_case():
    d, pages = inputs(direction="increase")
    d["judgment"]["subject"] = "Net liabilities"
    d["judgment"]["wording"].update(
        body="Will the next annual net liabilities fall below the latest annual net liabilities?",
        mention="net liabilities")
    d["judgment"]["arguments"][0]["predicate"] = "fall below the latest annual net liabilities"
    pages[0]["text"] = "Our net liabilities are reviewed annually."
    driver, = d["drivers"]
    driver["subject"] = "Net liabilities"
    driver["wording"].update(mention="net liabilities increase",
                             body="The center attributes the increase primarily to equipment purchases.")
    pages[-1]["text"] = (
        "Our net liabilities of USD 4.9 million at FY2020 represented an increase of USD 2.1 million "
        "from our net liabilities of USD 2.8 million at FY2019. This increase was due to equipment purchases.")
    rows = [r.model_copy(update=dict(metric_original="Net liabilities", metric_canonical="Net liabilities",
                unit="currency", unit_family="currency", unit_scale=1000, currency="USD",
                raw_unit="USD thousand", raw_value=f"({amount:,})", value=-amount*1000))
            for r, amount in zip(ROWS, (2811, 4903), strict=True)]
    return d, pages, rows


def test_negative_balance_change_uses_magnitude_and_source_printed_precision():
    d, pages, rows = monetary_case()
    driver, = compile_case(d, pages, rows=rows).explanations
    event = driver.change
    assert event.start.value > event.end.value and event.direction == "increase"
    assert event.start.raw == "(2,811)" and event.end.raw == "(4,903)"
    assert event.start.source_amount.text.strip() == "USD 2.8 million"
    assert event.end.source_amount.text.strip() == "USD 4.9 million"
    assert event.source_delta.text.strip() == "USD 2.1 million"
    assert event.start.source_period.start > event.end.source_period.start


@pytest.mark.parametrize("before,after", [
    ("2.1", "2.4"), ("2.1", "-2.1"), ("2.8", "2.9"), ("4.9", "4.8"),
    ("USD", "EUR"), ("million", "thousand"), ("FY2019", "FY2018"),
    ("from our net liabilities", "from our restricted net liabilities"),
    ("an increase", "a decrease"), ("This increase", "This decrease"),
    ("This increase", "Another increase"), ("was due", "was not due")])
def test_wrong_units_values_operands_and_causes_remain_rejected(before, after):
    d, pages, rows = monetary_case()
    pages[-1]["text"] = pages[-1]["text"].replace(before, after)
    with pytest.raises(ValueError):
        compile_case(d, pages, rows=rows)


def alias_case():
    d, pages, rows = monetary_case()
    j = d["judgment"]
    j["subject"] = "Consolidated net liabilities"
    j["wording"].update(
        body="Will the next annual obligations fall below the latest annual obligations on a consolidated basis?",
        mention="obligations", link="paraphrase")
    j["arguments"][0]["predicate"] = "fall below the latest annual obligations"
    pages[0]["text"] = "Our obligations rose from USD 2.8 million to USD 4.9 million."
    return d, pages, rows


def test_a_different_measure_label_requires_its_own_verified_series():
    d, pages, rows = alias_case()
    fact = compile_case(d, pages, rows=rows).decision
    assert fact.rows == tuple(r.id for r in rows)
    assert fact.comparison.display_subject == "net liabilities"
    assert fact.comparison.source_name.text == "obligations"
    assert fact.comparison.subject == "Consolidated net liabilities"


@pytest.mark.parametrize("excerpt", [
    "Our obligations were USD 2.8 million.",
    "Our obligations rose from USD 2.8 million to USD 5.2 million.",
    "Our obligations rose from USD 2.8 million to USD 2.8 million.",
    "Our obligations rose from EUR 2.8 million to EUR 4.9 million.",
    "Our obligations were reviewed. Sales rose from USD 2.8 million to USD 4.9 million.",
    "Our future obligations rose from USD 2.8 million to USD 4.9 million."])
def test_an_alias_cannot_borrow_unrelated_amounts_or_a_qualified_subject(excerpt):
    d, pages, rows = alias_case()
    pages[0]["text"] = excerpt
    with pytest.raises(ValueError):
        compile_case(d, pages, rows=rows)


def test_stale_series_cannot_be_restored_by_keeping_the_same_comparison_text():
    d, pages = inputs()
    saved, _, reload = restore(compile_case(d, pages), pages)
    saved["judgment"]["rows"].reverse()
    with pytest.raises(ValueError, match="Stale"):
        reload()
