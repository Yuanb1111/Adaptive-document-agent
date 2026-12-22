"""The selected contribution must own its signed measure, amount and comparison dates."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_movement import GraphCopy
from adaptive_document_agent.agent.exhibit_plan import Authorship, ExhibitPlan
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_causality import whole
from tests.test_exhibit_graph import branch, graph
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import scoped, submit


EVENT = ("Our project grants increased by 50.0% from USD 2.0 million as of June 30, 2019 "
         "to USD 3.0 million as of June 30, 2020")
REASON = "an increase of USD 0.6 million in central support, in line with renewed local donations"


def contribution(event=EVENT, reason=REASON, anchor="central support"):
    link = "mainly due to"
    text = f"{event}, {link} {reason}."
    case = whole(text, "date")
    _, _, evidence, plan, copy = case
    driver, = plan["drivers"]
    driver["scope"] = "2019-06-30 to 2020-06-30"
    driver["movement"].update(anchor=anchor, graph=dict(
        event=event, selected=1, branches=[
            branch(1, 0, "contributes", link, reason, "increase", "central support")]))
    del copy["driver_1"]["reason"]
    copy["driver_1"].update(phrases=[dict(node=1, phrase="central support")], emphasis="mainly")
    rows = list(evidence.observations.values())[:3]
    grid = [["Central support", "600", "1100", "1700"], ["Project grants", "1000", "2000", "3000"]]
    labels = [r.period for r in rows]
    table = ExtractedTable(table_id="source", page=1, headers=["label", *labels],
        column_types=["label", "amount", "amount", "amount"], column_periods=[None, *labels],
        column_scales=[None, 1000, 1000, 1000], column_currencies=[None, "USD", "USD", "USD"],
        raw_cells=deepcopy(grid), raw_body_lines=[" ".join(r) for r in grid],
        rows=[TableRow(page=1, cells=r) for r in grid])
    evidence.pages.append(DocumentPage(page_number=1, text=text + "\n\n" + "\n".join(table.raw_body_lines),
        tables=[table], raw_tables=[table.model_copy(deep=True)]))
    for col, item in enumerate(rows, 1):
        for index, cells in enumerate(grid):
            key = item.id if index else f"driver-{col}"
            witness = item.evidence[0].model_copy(update=dict(
                page=1, row_label=cells[0], text=cells[col], column_label=item.period))
            value = int(cells[col]) * 1000
            evidence.observations[key] = item.model_copy(update=dict(
                id=key, metric_original=cells[0], unit_family="currency", raw_value=cells[col],
                value=value, normalized_value=value, normalized_unit="currency", row_id=index, column_id=col,
                evidence=[witness]))
    evidence.result.observations = list(evidence.observations.values())
    evidence.result.document.pages = evidence.pages
    return scoped(case)


def test_only_the_signed_measure_owns_the_change_and_the_full_reason_survives_reloading():
    case = contribution()
    checked = verify(case)
    page, facts = submit(case, native=True)
    saved = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert saved.plan.model_dump() == case[3] and saved.project() == page.declaration
    driver, = facts.drivers
    edge = driver._source_fact.change
    branch_ref, = edge.attribution.graph.branches
    assert branch_ref.reason.text == REASON
    assert edge.attribution.anchor == branch_ref.measure == checked.causal.anchor
    assert "an increase in central support" in driver.description
    assert "local donations" not in driver.description
    evidence = case[2]
    validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
    evidence.pages[0].raw_tables[0].rows[0].cells[2] = "1150"
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("anchor", ["support", "support, in line", "local donations", "increase", "central"])
def test_a_signed_focus_requires_the_whole_measure_at_planning_and_copy_time(anchor):
    case = contribution(anchor=anchor)
    with pytest.raises(ValueError, match="signed focus"):
        verify(case)
    plan = ExhibitPlan.model_validate(case[3]).drivers[0].movement
    with pytest.raises(ValueError, match="signed focus"):
        GraphCopy.model_validate(case[4]["driver_1"]).projected(plan)


def test_an_archived_longer_anchor_can_still_identify_the_whole_measure():
    case = contribution(anchor="central support, in line with renewed local donations")
    checked = verify(case)
    assert checked.causal.graph.branches[0].measure.text == "central support"
    assert checked.causal.anchor.text.endswith("local donations")


@pytest.mark.parametrize("old,new", [
    ("50.0%", "49.9%"), ("50.0%", "50.1%"), ("50.0%", "-50.0%"),
    ("USD 3.0", "USD 2.9"), ("USD 2.0", "EUR 2.0"), ("June 30, 2019", "June 29, 2019"),
    ("USD 3.0 million", "USD 3.0 million EUR"),
    ("Our project grants", "Our planned project grants"),
])
def test_primary_levels_dates_and_rate_cannot_change(old, new):
    with pytest.raises(ValueError):
        verify(contribution(event=EVENT.replace(old, new)))


@pytest.mark.parametrize("old,new", [
    ("0.6", "0.5"), ("0.6", "1.0"), ("USD", "GBP"), ("million", "billion"),
    ("USD 0.6 million", "USD 700,000"), ("USD 0.6 million", "USD 0.6 million EUR"),
    ("of USD 0.6 million in central support", "in central support of USD 700,000"),
    ("an increase", "an increase in fees and an increase"),
    ("central support,", "central support in 2018,"),
    ("central support,", "central support resulting from new awards,"),
    ("in line with", "reflecting"),
    ("an increase", "a decrease"),
])
def test_reported_component_is_verified_independently_of_the_total(old, new):
    with pytest.raises(ValueError):
        verify(contribution(reason=REASON.replace(old, new)))


@pytest.mark.parametrize("field,value", [
    ("normalized_value", 110), ("column_id", 1), ("row_id", None), ("entity", "Other"),
    ("unit_scale", 1), ("raw_value", "1110"), ("raw_unit", "USD million"),
    ("period_start", "2031-01-01"),
    ("dimensions", {"table_context": "Another table"}), ("validation_status", "invalid"),
])
@pytest.mark.parametrize("component", [False, True])
def test_every_original_cell_is_independently_checked(field, value, component):
    case = contribution()
    cells = case[2].observations
    row = cells["driver-2"] if component else list(cells.values())[1]
    if field == "row_id":
        value = 1 - row.row_id
    assert getattr(row, field) != value
    cells[row.id] = row.model_copy(update={field: value})
    with pytest.raises(ValueError):
        verify(case)


def test_even_consistent_edits_to_sign_and_its_locator_must_match_the_component_cells():
    case = contribution(reason=REASON.replace("an increase", "a decrease"))
    graph(case)["branches"][0]["direction"] = "decrease"
    with pytest.raises(ValueError, match="contradicts"):
        verify(case)
