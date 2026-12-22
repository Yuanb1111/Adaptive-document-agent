"""Bind the declared label to the entire printed subject of a bare comparison."""
from copy import deepcopy
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_level_evidence import dimensionless_subject
from adaptive_document_agent.agent.exhibit_plan import ExhibitPlan
from tests.test_exhibit_graph import graph
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import submit
from tests.test_exhibit_ratio_levels import PAIR, _physical_comparison, comparison


@pytest.mark.parametrize("prefix", ["Our ", "The\n  ", "Our\t", "THE "])
def test_complete_source_name_is_located_without_changing_the_declared_label(prefix):
    phrase = prefix + "inventory\nturnover"
    case = comparison(phrase, declared="inventory turnover", label="Inventory turnover")
    plan = deepcopy(case[3])
    result = verify(case)
    literal = result.causal.subject
    assert literal.start == result.causal.event.start and literal.end == literal.start + len(phrase)
    assert literal.text == case[0].pages[literal.page][literal.start:literal.end] == phrase
    assert all(level.source_name == literal for level in result.levels)
    assert result.causal.explicit_subject == "inventory turnover"
    movement = ExhibitPlan.model_validate(plan).drivers[0].movement
    assert result.writing_data(movement)["source_subject"] == phrase
    assert case[3] == plan


def short_label():
    case = _physical_comparison()
    case[3]["drivers"][0]["movement"].update(source_subject="reserve ratio", anchor="sponsors deferred payments")
    graph(case).update(selected=3, event=graph(case)["event"] + ",")
    return case


@pytest.mark.parametrize("native", [True, False])
def test_short_and_full_declarations_bind_identical_cells_and_the_selected_nested_cause(native):
    case = short_label()
    full = short_label()
    full[3]["drivers"][0]["movement"]["source_subject"] = "Our reserve ratio"
    checked = verify(case)
    assert replace(checked, causal=replace(checked.causal, explicit_subject="Our reserve ratio")) == verify(full)
    _, facts = submit(case, native=native)
    driver, = facts.drivers
    edge = driver._source_fact.change
    assert edge.attribution.source_subject == "reserve ratio"
    assert edge.attribution.graph == checked.causal.graph and edge.attribution.graph.selected == 3
    assert edge.attribution.excerpt.text == case[0].pages[1]
    assert edge.source_comparison.text == graph(case)["event"]
    assert (edge.start, edge.end) == checked.levels
    assert edge.start.source_name.text == edge.end.source_name.text == "Our reserve ratio"
    assert [level.source_amount.text for level in checked.levels] == ["1.8", "1.2"]
    evidence = case[2]
    validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
    evidence.pages[1].raw_tables[0].raw_cells[1][2] = "1.20"
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("phrase", [
    "Our adjusted reserve ratio", "Their other reserve ratio", "North's reserve ratio",
    "Our the reserve ratio", "Our, reserve ratio", "Our-reserve ratio", "A reserve ratio",
    "Your reserve ratio", "Our reserve ratio for deposits", "Our reserve ratio only",
    "Our reserve ratio and the reserve ratio", "Our reserve ratio,",
])
def test_a_short_declaration_cannot_skip_or_change_any_other_words(phrase):
    with pytest.raises(ValueError):
        verify(comparison(phrase, declared="reserve ratio"))


@pytest.mark.parametrize("declared", ["ratio", "coverage ratio", "Their reserve ratio", "reserve ratios"])
def test_a_fragment_alias_or_different_possessor_cannot_own_the_pair(declared):
    with pytest.raises(ValueError):
        verify(comparison(declared=declared))


@pytest.mark.parametrize("possessive", ["Its", "Their"])
def test_a_short_label_cannot_assign_a_third_party_pronoun_to_the_displayed_series(possessive):
    _, catalog, evidence, plan, copy = short_label()
    movement = plan["drivers"][0]["movement"]
    text = "Peer B reported the following figures. " + movement["evidence"].replace("Our", possessive, 1)
    movement["evidence"] = evidence.pages[0].text = text
    event = movement["graph"]["event"]
    movement["graph"]["event"] = event.replace("Our", possessive, 1)
    for row in list(evidence.observations.values()):
        evidence.observations[row.id] = row.model_copy(update={"entity": "Issuer A"})
    evidence.result.observations = list(evidence.observations.values())
    case = ExhibitPassages([dict(page=1, text=text)]), catalog, evidence, plan, copy
    with pytest.raises(ValueError, match="complete source subject"):
        verify(case)


def test_clipping_the_event_and_the_quote_cannot_remove_a_qualification():
    case = comparison("Projected changes in our reserve ratio", declared="reserve ratio")
    graph(case)["event"] = "our reserve ratio " + PAIR
    movement = case[3]["drivers"][0]["movement"]
    movement["evidence"] = movement["evidence"].removeprefix("Projected changes in ")
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("before,after", [
    ("1.8", "1.80"), ("1.2", "1.1"), ("1.2", "1.2%"), ("1.2", "1.2 days"),
    ("2019", "2020"), ("decreased", "increased"), ("to 1.2", "and the coverage ratio fell to 1.2"),
])
def test_full_subject_cannot_substitute_for_the_exact_printed_pair(before, after):
    with pytest.raises(ValueError):
        verify(comparison(pair=PAIR.replace(before, after), declared="reserve ratio"))


@pytest.mark.parametrize("fault", ["row", "column", "scale", "source", "branch", "anchor"])
def test_short_declaration_still_requires_all_physical_and_causal_evidence(fault):
    case = short_label()
    evidence = case[2]
    table = evidence.pages[1].tables[0]
    if fault == "row":
        table.rows[0].cells[0] = "Other reserve ratio"
    elif fault == "column":
        table.column_periods[2] = "2020-06-30"
    elif fault == "scale":
        table.column_scales[2] = 1000
    elif fault == "source":
        evidence.pages[0].text = evidence.pages[0].text.replace("Our ", "Its ", 1)
    elif fault == "branch":
        graph(case)["branches"].pop()
        graph(case)["selected"] = 2
        case[3]["drivers"][0]["movement"].update(anchor="local donations")
    else:
        case[3]["drivers"][0]["movement"].update(anchor="local donations")
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("fault", ["legacy", "implicit", "detached", "alias", "other_page", "stale"])
def test_subject_expansion_is_local_to_the_same_declared_event_and_metric(fault):
    case = short_label()
    checked = verify(case)
    causal = checked.causal
    path = [case[2].observations[key] for key in checked.rows]
    proof = causal.excerpt
    short = replace(causal.subject, start=causal.subject.start + 4, text="reserve ratio")
    partial = replace(causal, subject=short)
    assert dimensionless_subject(partial, path, proof) == causal
    if fault == "legacy":
        partial = replace(partial, graph=replace(causal.graph, origin="legacy"))
    elif fault == "implicit":
        partial = replace(partial, explicit_subject=None)
    elif fault == "detached":
        partial = replace(partial, subject=replace(short, start=short.start + 1))
    elif fault == "alias":
        path[1] = path[1].model_copy(update={"metric_original": "Other ratio"})
    elif fault == "other_page":
        proof = replace(proof, page=proof.page + 1)
    else:
        proof = replace(proof, text=proof.text.replace("Our ", "Its ", 1))
    with pytest.raises(ValueError):
        dimensionless_subject(partial, path, proof)
