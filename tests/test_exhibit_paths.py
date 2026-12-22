"""A source path survives chunk boundaries, prose projection and publication."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_components import validate_component
from adaptive_document_agent.agent.exhibit_declarations import _matches
from adaptive_document_agent.agent.exhibit_facts import period_facts
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan, validate_plan
from adaptive_document_agent.agent.retained_page_sources import _check_reference_sources
from adaptive_document_agent.models.executive_brief import BriefQuote
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from tests.test_change_series import FLOW, LIST
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_plan import submit

CHAIN = "a decrease in fees resulting from an increase in enrollment because of local donations"


def chain(reason=CHAIN):
    case = whole(FLOW.replace("local donations", reason))
    case[4]["driver_1"]["reason"] = reason + "."
    return case


def test_multilevel_path_preserves_its_own_measures_signs_and_links():
    case = chain()
    _, facts = submit(case, native=True)
    fact, = facts.explanations
    proof = fact.change.attribution
    assert [(s.link.text, s.direction, s.measure and s.measure.text) for s in proof.steps] == [
        ("mainly due to", "decrease", "fees"), ("resulting from", "increase", "enrollment"),
        ("because of", None, None)]
    assert proof.steps[-1].reason == proof.anchor
    assert _matches(json.loads(json.dumps(fact.record())), fact)
    item = facts.drivers[0]
    page = NS(page_number=1, text=case[0].pages[1])
    validate_published_change(item, facts.coordinates, case[2].observations, [page])
    edit = replace(proof, steps=proof.steps[1:])
    item._source_fact = replace(fact, change=replace(fact.change, attribution=edit))
    with pytest.raises(ValueError, match="Stale"):
        validate_published_change(item, facts.coordinates, case[2].observations, [page])


@pytest.mark.parametrize("part", [
    "a decrease in project grants", "a decrease in enrollment", "fees decreased",
    "a decrease in fees but expenses rose", "an increase in 2017", "a decrease in it",
])
def test_cycles_independent_claims_and_unowned_changes_do_not_bridge_causes(part):
    with pytest.raises(ValueError):
        resolved(chain(CHAIN.replace("a decrease in fees", part)))


@pytest.mark.parametrize("edit", ["despite", "and", "not because of", "caused", "mainly because of"])
def test_disconnect_or_reversal_in_reader_copy_is_rejected(edit):
    case = chain()
    case[4]["driver_1"]["reason"] = CHAIN.replace("resulting from", edit) + "."
    with pytest.raises(ValueError, match="intermediate|negation"):
        submit(case)


def test_negation_cannot_reverse_the_first_step():
    case = chain()
    case[4]["driver_1"]["reason"] = "not " + CHAIN + "."
    with pytest.raises(ValueError, match="negation"):
        submit(case)


def verify(case):
    source, catalog, evidence, plan, _ = case
    options = catalog["driver_periods"]
    coords = period_facts(options, evidence.endpoints["a"])
    return validate_plan(ExhibitPlan.model_validate(plan), source, options, coords,
                         evidence.observations, evidence.pages)


def split_case(gap="\n  "):
    case = whole()
    source, _, evidence, plan, _ = case
    left, right = FLOW.split("mainly due to local donations", 1)
    pieces = [left.rstrip(), "mainly due to local", "donations" + right]
    original = gap.join(pieces)
    source.pages[1] = original
    evidence.pages.append(NS(page_number=1, text=original, tables=[]))
    pos = 0
    for i, part in enumerate(pieces, 1):
        key = f"p1.{i}"
        source[key] = BriefQuote(page=1, text=part)
        source.spans[key] = (1, pos, pos+len(part))
        pos += len(part) + len(gap)
    plan["drivers"][0].update(passages=["p1.3", "p1.1", "p1.2"])
    return case


def test_cross_fragment_quote_retains_exact_offsets_and_every_citation():
    case = split_case()
    case[3]["drivers"][0]["movement"]["passage"] = "p1.2"
    _, facts = submit(case)
    fact, = facts.explanations
    proof = fact.change.attribution
    assert proof.passages == ("p1.1", "p1.2", "p1.3")
    assert proof.excerpt.text == case[0].pages[1]
    assert proof.anchor.text == "local\n  donations"
    driver, = facts.drivers
    validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)
    driver.continuation_quotes.pop()
    with pytest.raises(ValueError, match="evidence"):
        validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)


@pytest.mark.parametrize("fault", ["gap", "missing", "overlap", "page", "edited", "no_original", "unused"])
def test_missing_or_disconnected_evidence_never_fills_a_gap(fault):
    case = split_case(" omitted words " if fault == "gap" else " ")
    source, _, evidence, plan, _ = case
    driver, = plan["drivers"]
    _, left, right = source.spans["p1.2"]
    if fault == "missing":
        driver["passages"].remove("p1.2")
    elif fault == "overlap":
        source.spans["p1.2"] = (1, left-2, right)
        source["p1.2"] = BriefQuote(page=1, text=source.pages[1][left-2:right])
    elif fault == "page":
        source.pages[2] = source["p1.2"].text
        source.spans["p1.2"] = (2, 0, len(source.pages[2]))
        source["p1.2"] = BriefQuote(page=2, text=source.pages[2])
    elif fault == "edited":
        evidence.pages[0].text = source.pages[1].replace("local", "other")
    elif fault == "no_original":
        evidence.pages.clear()
    elif fault == "unused":
        k = "p1.4"
        start = len(source.pages[1]) + 1
        evidence.pages[0].text = source.pages[1] = source.pages[1] + " Unrelated."
        source.spans[k] = (1, start, len(source.pages[1]))
        source[k] = BriefQuote(page=1, text="Unrelated.")
        driver["passages"].append(k)
        driver["movement"]["passage"] = k
    with pytest.raises(ValueError):
        verify(case)


def ratio():
    case = whole("Participation ratio increased from 0.5 as of June 30, 2018 to 0.8 as of "
                 "June 30, 2020 due to local donations.", "date")
    rows = case[2].observations
    for column, (row, value) in enumerate(zip(list(rows.values())[:3], [0.5, 0.6, 0.8], strict=True), 1):
        witness, = row.evidence
        witness = witness.model_copy(update=dict(text=str(value), row_label="Participation ratio",
                                                 column_label=row.period))
        rows[row.id] = row.model_copy(update=dict(metric_original="Participation ratio", unit="multiple",
            unit_scale=1, currency=None, raw_unit="", raw_value=str(value), value=value,
            column_id=column, evidence=[witness]))
    driver, = case[3]["drivers"]
    driver.update(subject="Participation ratio")
    driver["movement"].update(display_subject=driver["subject"], source_subject=driver["subject"])
    return case


@pytest.mark.parametrize("field,value", [
    ("raw_value", "0.50"), ("currency", "USD"), ("unit_scale", 1000), ("value", 0.51), ("unit", "currency"),
])
def test_dimensionless_levels_have_independent_literal_cell_checks(field, value):
    case = ratio()
    edge = resolved(case)
    assert [level.source_amount.text for level in edge.levels] == ["0.5", "0.8"]
    rows = case[2].observations
    first = rows[edge.rows[0]]
    rows[first.id] = first.model_copy(update={field: value})
    with pytest.raises(ValueError):
        resolved(case)


def component():
    _, catalog, evidence, plan, copy = whole(LIST, "date")
    labels = ["Funding", "Project grants", "Membership fees", "Total funding"]
    data = [[None]*3, ["1000", "2000", "3000"], ["750", "600", "400"], ["1750", "2600", "3400"]]
    rows = [NS(page=2, cells=[label, *cells], is_section_header=False, is_subtotal=False,
               alignment_status="resolved") for label, cells in zip(labels, data, strict=True)]
    physical = "\n".join("  ".join(c for c in r.cells if c) for r in rows)
    table = NS(page=2, table_id="source", rows=rows, column_periods=[None])
    source = ExhibitPassages([dict(page=1, text=LIST), dict(page=2, text=physical)])
    evidence.pages.extend([NS(page_number=1, text=LIST, tables=[]), NS(page_number=2, text=physical, tables=[table])])
    items = evidence.observations
    for row in list(items.values())[3:]:
        items[row.id] = row.model_copy(update={"table_id": "interim"})
    for index, row in enumerate(list(items.values())[:3], 1):
        table.column_periods.append(row.period)
        items[row.id] = row.model_copy(update=dict(metric_original=labels[0], column_id=index,
            evidence=[row.evidence[0].model_copy(update={"page": 2})], validation_status="valid"))
    pair = dict(group=labels[-1], item=labels[1], group_passage="p2.1", item_passage="p2.1")
    plan["qualification"].update(subject=labels[1], role="scope_limit", contrast=pair, passages=["p2.1"])
    driver = plan["drivers"][0]
    driver.update(subject=labels[0])
    driver["movement"].update(display_subject=labels[0])
    copy["qualification"]["wording"].update(body="Total funding includes project grants.", mention="project grants")
    return source, catalog, evidence, plan, copy


def test_component_attaches_to_its_table_and_reader_copy_without_changing_the_wire():
    case = component()
    original = deepcopy(case[3])
    _, facts = submit(case, native=True)
    edge = facts.limitation.table_component
    assert (edge.section_row, edge.item_row, edge.total_row) == (0, 1, 3)
    assert [c.raw for c in edge.cells] == ["1000", "2000", "3000"]
    assert [c.total_raw for c in edge.cells] == ["1750", "2600", "3400"]
    assert facts.explanations[0].subject == "Project grants"
    assert "Project grants increased" in facts.explanations[0].text
    assert case[3] == original and original["drivers"][0]["subject"] == "Funding"
    assert _matches(json.loads(json.dumps(facts.limitation.record())), facts.limitation)
    pages, rows = case[2].pages, case[2].observations
    page = NS(message=facts.narrative, all_context_evidence=[edge.item, edge.total], source_context=[])
    _check_reference_sources(page, facts.bound_decision, pages)
    with pytest.raises(ValueError, match="narrative"):
        _check_reference_sources(NS(message="Revised statement"), facts.bound_decision, pages)
    page.all_context_evidence.pop()
    with pytest.raises(ValueError, match="table row"):
        _check_reference_sources(page, facts.bound_decision, pages)
    validate_component(edge, pages, rows, set(rows))
    row = rows[edge.cells[1].observation]
    with pytest.raises(ValueError):
        validate_component(edge, pages, {**rows, row.id: row.model_copy(update={"unit_scale": 1})}, set(rows))
    pages[1].tables[0].rows[2].cells[1] = "800"
    with pytest.raises(ValueError):
        validate_component(edge, pages, rows, set(rows))


def test_a_total_containing_the_item_name_cannot_bypass_the_table_check():
    case = component()
    source, _, evidence, plan, _ = case
    changed = source.pages[2].replace("Total funding", "Total project grants")
    source.pages[2] = evidence.pages[1].text = changed
    source["p2.1"] = BriefQuote(page=2, text=changed)
    source.spans["p2.1"] = (2, 0, len(changed))
    plan["qualification"]["contrast"]["group"] = "Total project grants"
    with pytest.raises(ValueError, match="detail row"):
        verify(case)


@pytest.mark.parametrize("body", [
    "Total funding excludes project grants.", "Total funding does not include project grants.",
    "Project grants include total funding.",
])
def test_reader_text_cannot_reverse_a_proven_table_relation(body):
    case = component()
    case[4]["qualification"]["wording"].update(body=body, mention="project grants" if body.startswith("Total")
                                              else "Project grants")
    with pytest.raises(LLMResponseError, match="Contradictory table membership"):
        submit(case)


@pytest.mark.parametrize("fault", [
    "title", "wrong_total", "new_section", "duplicate_item", "duplicate_table", "wrong_table", "column",
    "unverified", "edited_cell", "foreign_row", "label", "page", "total_as_subject", "detached_total",
])
def test_unrelated_or_ambiguous_rows_cannot_establish_membership(fault):
    case = component()
    source, _, evidence, plan, _ = case
    page = evidence.pages[1]
    table, = page.tables
    row = next(iter(evidence.observations.values()))
    if fault == "title":
        table.rows[0].cells[0] = "Costs"
    elif fault == "wrong_total":
        table.rows[3].cells[0] = "Total fees"
    elif fault == "new_section":
        table.rows[2].is_section_header = True
    elif fault == "duplicate_item":
        table.rows[2].cells[0] = "Project grants"
    elif fault == "duplicate_table":
        page.tables.append(deepcopy(table))
    elif fault == "wrong_table":
        table.table_id = "other"
    elif fault == "column":
        table.column_periods[1] = "2017-06-30"
    elif fault == "unverified":
        table.rows[2].alignment_status = "ambiguous"
    elif fault == "edited_cell":
        row.raw_value = "1010"
    elif fault == "foreign_row":
        row.row_id = 2
    elif fault == "label":
        row.evidence[0].row_label = "Membership fees"
    elif fault == "page":
        table.page = 3
    elif fault == "total_as_subject":
        plan["drivers"][0]["movement"]["source_subject"] = "Funding"
    elif fault == "detached_total":
        page.text = source.pages[2].replace("Total funding", "Other section\nTotal funding")
    with pytest.raises(ValueError):
        verify(case)
