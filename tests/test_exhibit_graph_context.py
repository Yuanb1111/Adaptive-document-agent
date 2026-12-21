"""Global role ambiguity, local attribution and cross-table physical witnesses."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_facts import period_facts
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan, validate_plan
from adaptive_document_agent.agent.exhibit_graph_copy import qualitative_text
from adaptive_document_agent.services.claim_facts import Reference
from tests.test_change_series import FLOW
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_graph import branch
from tests.test_exhibit_plan import submit


EVENT = FLOW.split(", mainly due to")[0]
EARLY = EVENT + ", mainly due to local donations."
OTHER = "Trade subsidies declined in 2022, mainly due to local donations."


def declared(text, event=EVENT, reason="local donations", link="mainly due to"):
    case = whole(text)
    move = case[3]["drivers"][0]["movement"]
    move.update(anchor=reason, graph=dict(event=event, selected=1, branches=[
        branch(1, 0, "contributes", link, reason)]))
    wording = case[4]["driver_1"]
    del wording["reason"]
    wording["phrases"] = [dict(node=1, phrase=reason)]
    return case


@pytest.mark.parametrize("front", [True, False])
@pytest.mark.parametrize("wrap", [" ", "\n", "    "])
def test_repeated_branch_binds_only_to_its_own_dated_event(front, wrap):
    stated = EARLY.replace("local donations", "local" + wrap + "donations")
    text = OTHER + " " + stated if front else stated + " " + OTHER
    case = declared(text)
    proof = resolved(case).causal
    assert proof.anchor.start == text.index(stated) + stated.index("local")
    assert text[proof.anchor.start:proof.anchor.end] == proof.anchor.text
    _, compiled = submit(case)
    assert compiled.explanations[0].change.attribution.graph == proof.graph


def test_repeated_event_must_also_own_the_declared_reason():
    other = EARLY.replace("local donations", "different awards")
    text = other + " " + EARLY
    bound = resolved(declared(text)).causal
    assert bound.event.start == len(other)+1
    assert bound.event.end < bound.link.start < bound.anchor.start


@pytest.mark.parametrize("text", [
    EARLY+" "+EARLY,
    EVENT+", mainly due to local donations and local donations.",
    EVENT+", mainly due to other support. "+OTHER,
    EVENT+", mainly due to other support. Project costs increased mainly due to local donations.",
    EVENT+", not mainly due to local donations. "+OTHER,
    EVENT+", mainly due to local donations, partly offset by losses. "+OTHER,
])
def test_repeated_phrase_is_not_permission_to_choose_the_first_or_ignore_conflicts(text):
    with pytest.raises(ValueError):
        resolved(declared(text))


def test_repeated_nested_reason_uses_its_parent_and_link_as_well_as_its_event():
    text = (OTHER+" "+EVENT+", mainly due to grants funded by local donations.")
    case = declared(text)
    graph = case[3]["drivers"][0]["movement"]["graph"]
    graph.update(selected=2, branches=[branch(2, 1, "contributes", "funded by", "local donations"),
                                       branch(1, 0, "contributes", "mainly due to", "grants")])
    proof = resolved(case).causal
    assert proof.anchor.start == text.rindex("local donations")
    graph["branches"][0]["parent"] = 2
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("window", ["in the last 9 months", "over the preceding 3 years", "during the past 8 weeks"])
def test_numeric_calendar_context_remains_in_the_reason_not_the_qualitative_slot(window):
    text = EVENT + ", mainly due to local donations " + window + "."
    case = declared(text, reason="local donations "+window)
    case[4]["driver_1"]["phrases"][0]["phrase"] = "local donations"
    assert qualitative_text("local donations "+window) == "local donations"
    proof = submit(case)[1].explanations[0].change.attribution
    assert proof.anchor.text.endswith(window) and proof.graph.branches[0].reason.text.endswith(window)


HEADER = "As of June 30,\n2018 2019 2020"
UNIT = "USD thousand"
SERIES = "Project grants 1000 2000 3000"
STATEMENT = "Our relatively higher project grants recorded as of June 30, 2020"
BODY = "Other funds 500 600 700\n" + SERIES + "\nTotal 1500 2600 3700"
PROSE = "Net assets are reported separately. " + STATEMENT + " were due to local donations."


def table_case():
    text = "\n\n".join([HEADER, UNIT, BODY, PROSE])
    raw = "\n".join([HEADER, BODY, PROSE])
    _, catalog, evidence, plan, copy = whole(text, "date")
    source = ExhibitPassages([dict(page=1, text=text)])
    driver = plan["drivers"][0]
    driver.update(passages=list(source), scope="2020-06-30")
    driver["movement"].update(evidence=raw, graph=dict(event="\n".join([HEADER, SERIES, STATEMENT]),
        selected=1, branches=[branch(1, 0, "contributes", "due to", "local donations")]))
    copy["driver_1"] = dict(form="named", link="to", emphasis="", phrases=[dict(node=1, phrase="local donations")])
    table = NS(table_id="table", page=1, column_periods=[None,"2018-06-30","2019-06-30","2020-06-30"],
               raw_header_lines=[*HEADER.splitlines(), UNIT],
               rows=[NS(page=1, alignment_status="resolved", cells=["Project grants", "1000", "2000", "3000"])])
    evidence.pages.append(NS(page_number=1, text=text, tables=[table]))
    for col, (oid, row) in enumerate(list(evidence.observations.items())[:3], 1):
        evidence.observations[oid] = row.model_copy(update=dict(table_id="table", row_id=0, column_id=col,
            evidence=[row.evidence[0].model_copy(update=dict(table_id="table", page=1))]))
    return source, catalog, evidence, plan, copy


def verify(case):
    source, catalog, evidence, plan, _ = case
    opts = catalog["driver_periods"]
    return validate_plan(ExhibitPlan.model_validate(plan), source, opts, period_facts(opts, evidence.endpoints["a"]),
                         evidence.observations, evidence.pages)[0]


def test_row_projection_preserves_actual_quotes_and_does_not_create_a_comparison():
    case = table_case()
    source, _, evidence, plan, _ = case
    original = deepcopy(plan)
    resolved_event = verify(case)
    assert plan == original
    assert resolved_event.causal.event.text == STATEMENT
    assert resolved_event.causal.excerpt.text == source.pages[1]
    assert len(resolved_event.rows) == 1
    bound = resolved_event.period.evidence_row
    assert bound.header.text == HEADER and bound.unit.text == UNIT
    assert bound.row.text == SERIES and bound.cell.text == "3000"
    for ref in (bound.header, bound.unit, bound.row, bound.cell):
        assert isinstance(ref,Reference) and source.pages[1][ref.start:ref.end] == ref.text
    _, facts = submit(case)
    driver, = facts.drivers
    validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
    fact = driver._source_fact
    broken = replace(bound, cell=replace(bound.cell, start=bound.cell.start-1))
    altered = replace(fact.change.period, evidence_row=broken)
    driver._source_fact = replace(fact, change=replace(fact.change, period=altered))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("field,before,after", [
    ("event","June 30","April 30"), ("event","2018 2019","2019 2018"),
    ("event","2000","2001"), ("event","Project grants","Other funds"),
    ("event","higher","lower"), ("event","2020","2019"),
    ("evidence","500","510"), ("evidence","Other funds 500 600 700",""),
    ("evidence","Net assets are reported separately.",""),
    ("evidence","higher","higher foreign"), ("evidence","due to","not due to"),
])
def test_cannot_discard_an_inconvenient_part_of_a_table_or_statement(field, before, after):
    case = table_case()
    move = case[3]["drivers"][0]["movement"]
    data = move["graph"] if field == "event" else move
    assert before in data[field]
    data[field] = data[field].replace(before, after)
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("change", ["columns","header","amount","alignment","unit","duplicate","date","sign","table",
                                     "value", "as_of_date", "period_end", "column_id"])
def test_cannot_rebind_a_declaration_to_other_physical_table_evidence(change):
    case = table_case()
    table = case[2].pages[0].tables[0]
    driver = case[3]["drivers"][0]
    if change == "columns":
        table.column_periods[1] = "2018-07-01"
    elif change == "header":
        table.raw_header_lines[0] = "As of July 1,"
    elif change == "amount":
        table.rows[0].cells[2] = "2010"
    elif change == "unit":
        table.raw_header_lines[-1] = "USD billion"
    elif change == "alignment":
        table.rows[0].alignment_status = "uncertain"
    elif change == "duplicate":
        case[2].pages[0].tables.append(deepcopy(table))
    elif change == "date":
        driver["scope"] = "2019-06-30"
    elif change == "sign":
        driver["movement"]["direction"] = "decrease"
    elif change == "table":
        table.table_id = "other"
    else:
        obs = case[2].observations
        key = next(iter(obs))
        edit = {"value": 70, "as_of_date": "2018-01-02", "period_end": "2018-05-31", "column_id": 4}
        obs[key] = obs[key].model_copy(update={change: edit[change]})
    with pytest.raises(ValueError):
        verify(case)
