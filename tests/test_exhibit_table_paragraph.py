"""A displayed row can precede a complete comparison without becoming part of its prose."""
from copy import deepcopy
import json

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_cross_sentence import OFFSET, continuation
from tests.test_exhibit_graph import graph
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_level_evidence import REVERSED
from tests.test_exhibit_plan import submit


EVENT = REVERSED.split(" This increase")[0]
CELLS = ["Project grants", "1000", "2000", "3000"]
ROW = "Project grants        1000   2000    3000"
BREAKDOWN = [["Central support", "600", "1100", "1700"], ["Total local grants", "400", "900", "1300"]]


def paragraph_case(*, row=ROW, event=EVENT, subject="our project grants", prefix="", gap="\n\n\n   "):
    _, catalog, evidence, plan, copy = continuation(event=event, offset=OFFSET, basis="date")
    driver, = plan["drivers"]
    move = driver["movement"]
    prose = move["evidence"]
    detail = "\n".join(" ".join(cells) for cells in BREAKDOWN)
    text = "USD thousand\n" + detail + "\n\n" + row + gap + prefix + prose
    source = ExhibitPassages([dict(page=1, text=text)])
    driver["passages"] = list(reversed(source))[:2]
    move.update(source_subject=subject, passage=driver["passages"][0])
    plan["judgment"]["passages"] = [driver["passages"][-1]]
    plan["qualification"]["passages"] = [move["passage"]]
    grid = [*BREAKDOWN, CELLS]
    table = ExtractedTable(table_id="grants", page=1, unit_header="USD thousand",
                           column_periods=[None, "2018-06-30", "2019-06-30", "2020-06-30"],
                           column_scales=[None, 1000, 1000, 1000], column_currencies=[None, "USD", "USD", "USD"],
                           raw_cells=deepcopy(grid), rows=[TableRow(page=1, cells=cells.copy()) for cells in grid])
    evidence.pages.append(DocumentPage(page_number=1, text=text, tables=[table],
                                       raw_tables=[table.model_copy(deep=True)]))
    for col, (oid, item) in enumerate(list(evidence.observations.items())[:3], 1):
        ref = item.evidence[0].model_copy(update=dict(page=1, table_id=table.table_id, row_label=CELLS[0],
                                                     column_label=f"column_{col+1}", text=item.raw_value))
        evidence.observations[oid] = item.model_copy(update=dict(
            table_id=table.table_id, row_id=2, column_id=col, evidence=[ref]))
        for index, cells in enumerate(BREAKDOWN):
            key = f"component_{index}_{col}"
            value = int(cells[col]) * 1000
            proof = ref.model_copy(update=dict(row_label=cells[0], text=cells[col]))
            evidence.observations[key] = evidence.observations[oid].model_copy(update=dict(
                id=key, metric_original=cells[0], row_id=index, raw_value=cells[col],
                value=value, normalized_value=value, evidence=[proof]))
    return source, catalog, evidence, plan, copy


@pytest.mark.parametrize("subject", ["our project grants", "Project grants"])
def test_full_table_row_and_new_paragraph_keep_distinct_roles_through_publication(subject):
    case = paragraph_case(subject=subject)
    source, _, evidence, plan, _ = case
    submitted = deepcopy(plan)
    checked = verify(case)
    assert checked.causal.event.text == EVENT
    assert checked.causal.event.start == source.spans["p1.3"][1]
    assert checked.causal.excerpt.text == source["p1.3"].text
    assert checked.causal.subject.text == subject.lower()
    assert checked.delta.text == "USD 2.0 million"
    assert [(level.period, level.raw, level.source_amount.text) for level in checked.levels] == [
        ("2018-06-30", "1000", "USD 1.0 million"), ("2020-06-30", "3000", "USD 3.0 million")]
    assert [b.role for b in checked.causal.graph.branches] == ["contributes", "offsets"]
    page, facts = submit(case, native=True)
    assert page.authorship.plan.model_dump() == plan == submitted
    driver, = facts.drivers
    fact = driver._source_fact
    assert fact.passage_ids == ("p1.3", "p1.2")
    assert [p.text for p in fact.evidence] == [source[key].text for key in fact.passage_ids]
    assert json.loads(fact.change.attribution.declared_graph) == graph(case)
    validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
    evidence.pages[0].tables[0].rows[2].cells[2] = "2099"
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("change", [
    "missing_table", "duplicate", "table_owner", "row_owner", "unaligned", "period", "cell",
    "column", "display_owner", "currency", "raw", "value", "row_page", "stale_source",
])
def test_every_cell_must_be_owned_by_the_same_displayed_series(change):
    case = paragraph_case()
    evidence = case[2]
    page, = evidence.pages
    table, = page.tables
    if change == "missing_table":
        page.tables.clear()
    elif change == "duplicate":
        page.tables.append(table.model_copy(deep=True))
    elif change == "table_owner":
        table.table_id = "fees"
    elif change == "row_owner":
        table.rows[2].cells[0] = "Fees"
    elif change == "unaligned":
        table.rows[2].alignment_status = "ambiguous"
    elif change == "period":
        table.column_periods[2] = "2019-07-01"
    elif change == "cell":
        table.rows[2].cells[2] = "2500"
    elif change == "row_page":
        table.rows[2].page = 2
    elif change == "stale_source":
        page.text = page.text.replace("1000", "1001")
    else:
        # An intermediate observation is still part of the displayed row.
        oid, row = list(evidence.observations.items())[1]
        update = {"column": dict(column_id=3), "display_owner": dict(table_id="other"),
                  "currency": dict(currency="EUR"), "raw": dict(raw_value="2010"),
                  "value": dict(value=2_100_000)}[change]
        evidence.observations[oid] = row.model_copy(update=update)
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("kwargs", [
    dict(row=ROW + " subject to confirmation"), dict(row="Forecast " + ROW),
    dict(row=ROW.replace("2000", "2100")), dict(row=ROW.replace("2000", "")),
    dict(prefix="It was not the case that "), dict(gap="\n"),
    dict(subject="our unrestricted project grants"),
    dict(event=EVENT.replace("had project grants", "had restricted project grants")),
    dict(event=EVENT.replace("from our project grants", "from our unrestricted project grants")),
    dict(event=EVENT.replace("from our project grants", "from their project grants")),
    dict(event=EVENT.replace("USD 2.0", "USD 2.4")), dict(event=EVENT.replace("USD 3.0", "USD 3.4")),
])
def test_no_qualifier_or_changed_measure_can_be_hidden_at_the_table_boundary(kwargs):
    case = paragraph_case(**kwargs)
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("change", ["omit", "flip", "shorten", "primary", "opposite"])
def test_continued_attribution_must_retain_all_roles_in_their_original_paragraph(change):
    case = paragraph_case()
    move = case[3]["drivers"][0]["movement"]
    branches = graph(case)["branches"]
    if change in {"omit", "shorten"}:
        branches.pop()
        if change == "shorten":
            move["evidence"] = move["evidence"].split(" This was")[0]
    elif change == "flip":
        branches[-1]["role"] = "contributes"
    elif change == "primary":
        move["passage"] = "p1.2"
    else:
        move["direction"] = "decrease"
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("old,new", [
    ("USD 1.7", "USD 1.8"), ("USD 1.3", "USD 1.1"), ("USD 1.3", "EUR 1.3"),
    ("central support", "expected central support"), ("and local grants", "and estimated local grants"),
    ("local grants", "other grants"), ("local grants", "central support"),
    ("million, which", "million after restatement, which"),
    ("support of USD 1.7 million", "support"), ("and local", "or local"),
])
def test_breakdown_requires_every_original_amount_with_its_own_unqualified_label(old, new):
    assert old in EVENT
    case = paragraph_case(event=EVENT.replace(old, new))
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("fault", [
    "missing", "duplicate", "label", "raw", "amount", "currency", "scale", "period", "column",
    "source", "witness", "table_value", "raw_cells", "ambiguous_label", "header_scale", "header_currency",
])
def test_each_breakdown_component_has_its_own_physical_evidence(fault):
    case = paragraph_case()
    evidence = case[2]
    page, = evidence.pages
    table, = page.tables
    oid = "component_1_3"
    obs = evidence.observations[oid]
    if fault == "missing":
        del evidence.observations[oid]
    elif fault == "duplicate":
        evidence.observations["duplicate"] = obs.model_copy(update=dict(id="duplicate"))
    elif fault == "source":
        page.text = page.text.replace("1300", "1350")
    elif fault == "witness":
        obs.evidence[0].row_label = "Other grants"
    elif fault == "table_value":
        table.rows[1].cells[3] = "1400"
    elif fault == "raw_cells":
        table.raw_cells[1][3] = "1400"
    elif fault == "ambiguous_label":
        table.rows.append(TableRow(page=1, cells=["Local grants", "200", "400", "900"]))
    elif fault == "header_scale":
        table.column_scales[3] = 1
    elif fault == "header_currency":
        table.column_currencies[3] = "GBP"
    else:
        update = {"label": dict(metric_original="Fees"), "amount": dict(value=1_600_000),
                  "raw": dict(raw_value="1600"), "period": dict(period="2020-07-01"),
                  "column": dict(column_id=2), "scale": dict(unit_scale=1), "currency": dict(currency="EUR")}
        evidence.observations[oid] = obs.model_copy(update=update[fault])
    with pytest.raises(ValueError):
        verify(case)


def test_a_total_named_as_a_category_still_needs_its_exact_physical_label():
    case = paragraph_case()
    observations = case[2].observations
    oid = "component_1_3"
    observations[oid] = observations[oid].model_copy(update=dict(
        metric_original="Local grants", category_dimensions={"category": "Total local grants"}))
    assert verify(case).delta.text == "USD 2.0 million"
    observations[oid].category_dimensions["category"] = "Other grants"
    with pytest.raises(ValueError):
        verify(case)
