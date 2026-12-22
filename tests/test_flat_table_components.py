"""A whole-table total needs a physical, additive, same-period proof."""
from copy import deepcopy
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_author import planned_exhibits
from adaptive_document_agent.agent.exhibit_components import bind_component, component_choices, validate_component
from adaptive_document_agent.agent.exhibit_facts import period_facts
from adaptive_document_agent.agent.exhibit_plan import ScopeContrast
from adaptive_document_agent.models.table import ExtractedTable, TableRow
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from adaptive_document_agent.services.llm.gateway import LLMGateway
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_paths import component
from tests.test_exhibit_scopes import packet


def flat():
    _, catalog, evidence, _, _ = component()
    page = evidence.pages[1]
    old = page.tables[0]
    raw = [row.cells[:] for row in old.rows[1:]]
    raw[-1][0] = "Total"
    table = ExtractedTable(
        page=2, table_id="source", headers=["Metric", *old.column_periods[1:]],
        column_periods=old.column_periods, column_types=["label"] + ["amount"] * 3,
        column_currencies=[None] + ["USD"] * 3, column_scales=[None] + [1000] * 3,
        default_raw_unit="USD thousand", default_unit="currency", default_currency="USD",
        default_unit_scale=1000, raw_cells=deepcopy(raw), raw_cells_include_headers=False,
        raw_header_lines=["As of June 30,", "2018 2019 2020", "USD thousand"],
        raw_body_lines=[" ".join(row) for row in raw], rows=[TableRow(cells=r, page=2) for r in raw])
    page.tables = [table]
    page.text = "\n".join([*table.raw_header_lines, *table.raw_body_lines])
    source = ExhibitPassages([dict(page=2, text=page.text)])
    for row in evidence.observations.values():
        if row.table_id == table.table_id:
            row.row_id = 0
            row.metric_original = raw[0][0]
            row.evidence[0].text = row.raw_value
            row.evidence[0].column_label = table.headers[row.column_id]
    coords = period_facts(catalog["driver_periods"], evidence.endpoints["a"])
    def passage(label):
        return next(k for k, v in source.items() if label in v.text)
    pair = ScopeContrast(group="Total", item="Project grants", group_passage=passage("Total"),
                         item_passage=passage("Project grants"))
    return NS(pair=pair, source=source, table=table, page=page, rows=evidence.observations,
              args=(pair, source, coords, evidence.observations, [page]))


def test_first_body_row_has_no_fabricated_section_and_roundtrips():
    case = flat()
    edge = bind_component(*case.args)
    assert (edge.section_row, edge.item_row, edge.total_row) == (None, 0, 2)
    assert edge.block.text == "\n".join(case.table.raw_body_lines)
    assert edge.item.text == case.table.raw_body_lines[0]
    assert edge.total.text == case.table.raw_body_lines[-1]
    assert [(c.raw, c.total_raw) for c in edge.cells] == [
        ("1000", "1750"), ("2000", "2600"), ("3000", "3400")]
    validate_component(edge, [case.page], case.rows, set(case.rows))
    case.table.rows[1].cells[1] = "700"
    with pytest.raises(ValueError):
        validate_component(edge, [case.page], case.rows, set(case.rows))


def test_only_displayed_rows_with_supplied_physical_passages_are_offered():
    case = flat()
    supplied = {k: q.text for k, q in case.source.items()}
    assert component_choices(case.source, supplied, *case.args[2:]) == [case.pair.model_dump()]
    assert not component_choices(case.source, supplied, {}, case.rows, [case.page])
    assert not component_choices(case.source, {}, *case.args[2:])
    assert not component_choices(case.source, {**supplied, case.pair.group_passage: "Total"}, *case.args[2:])
    case.table.raw_cells[1][2] = "5000"
    assert not component_choices(case.source, supplied, *case.args[2:])


def test_contradictory_raw_snapshot_blocks_both_authorship_and_publication():
    case = flat()
    case.page.raw_tables = [deepcopy(case.table)]
    edge = bind_component(*case.args)
    case.page.raw_tables[0].column_periods[1] = "2017-06-30"
    with pytest.raises(ValueError, match="physical fragment"):
        bind_component(*case.args)
    with pytest.raises(ValueError, match="physical fragment"):
        validate_component(edge, [case.page], case.rows, set(case.rows))


def test_swapped_display_periods_cannot_be_hidden_by_an_unchanged_set_of_ids():
    case = flat()
    coords = case.args[2]
    a, b = case.table.column_periods[1:3]
    coords[a], coords[b] = coords[b], coords[a]
    with pytest.raises(ValueError, match="displayed period"):
        bind_component(*case.args)
    assert not component_choices(case.source, {k: q.text for k, q in case.source.items()}, *case.args[2:])


@pytest.mark.parametrize("total", [["3000", "6000"], ["3000(1)", "6000(2)"]])
def test_even_exact_cumulative_totals_are_not_same_column_membership(total):
    case = flat()
    # These amounts correctly sum the first two and all three displayed periods.
    # Neither amount belongs to a single displayed column.
    t = case.table
    t.rows[-1].cells = ["Total", *total]
    t.raw_cells[-1] = t.rows[-1].cells[:]
    t.raw_body_lines[-1] = " ".join(t.rows[-1].cells)
    case.page.text = "\n".join([*t.raw_header_lines, *t.raw_body_lines])
    source = ExhibitPassages([dict(page=2, text=case.page.text)])
    pair = case.pair.model_copy(update={
        "item_passage": next(k for k, q in source.items() if case.pair.item in q.text),
        "group_passage": next(k for k, q in source.items() if "Total" in q.text)})
    with pytest.raises(ValueError, match="detail row"):
        bind_component(pair, source, *case.args[2:])
    assert not component_choices(source, {k: q.text for k, q in source.items()}, *case.args[2:])


@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("omit", [False, True])
def test_fresh_facts_issue_the_verified_pair_and_reject_an_unissued_one(repair, omit):
    source, catalog, evidence, plan, copy = component()
    plan["drivers"] = []
    del copy["driver_1"]
    gateway = strict_gateway(dict(a=plan), dict(a=copy))
    payload = (dict(owners={"a": dict(finding=catalog, issue="Check the scope")}) if repair
               else dict(findings={"a": catalog}))
    payload["original_passages"] = {k: q.text for k, q in source.items() if not omit or q.page != 2}
    args = (gateway, ["a"], {}, {"a": catalog}, source, evidence, payload, (), ())
    with patch.object(LLMGateway, "replays_responses", False):
        if omit:
            with pytest.raises(LLMResponseError, match="verified options"):
                planned_exhibits(*args)
        else:
            planned_exhibits(*args)
    expected = [] if omit else [plan["qualification"]["contrast"]]
    assert packet(gateway.client.calls[0])["table_contrasts"] == {"a": expected}
    assert len(gateway.client.calls) == (1 if omit else 2)
    assert "table_contrasts" not in payload


@pytest.mark.parametrize("fault", [
    "duplicate_table", "wrong_raw", "wrong_scale", "wrong_unit", "wrong_value", "wrong_label",
    "mismatched_period", "unknown_period", "repeated_period", "unaligned", "foreign_page",
    "nested", "subgroup", "prior_total", "continuation", "missing_display", "detached",
    "duplicate_block", "wrong_citation", "malformed", "nonadditive", "deduction",
    "extra_column", "stale_header", "missing_raw_body", "conflicting_basis",
    "changed_normalized", "derived", "foreign_origin", "percent_tier",
])
def test_bad_or_ambiguous_flat_evidence_cannot_bind(fault):
    case = flat()
    t = case.table
    obs = next(iter(case.rows.values()))
    if fault == "duplicate_table":
        case.page.tables.append(deepcopy(t))
    elif fault == "wrong_raw":
        t.raw_cells[1][1] = "701"
    elif fault == "wrong_scale":
        t.column_scales[2] = 1
    elif fault == "wrong_unit":
        t.column_currencies[2] = "EUR"
    elif fault == "wrong_value":
        obs.value *= 10
    elif fault == "wrong_label":
        obs.metric_original = "Other"
    elif fault == "mismatched_period":
        t.rows[1].column_periods = [None, "2019-06-30", None, None]
    elif fault == "unknown_period":
        t.column_periods[2] = None
    elif fault == "repeated_period":
        t.column_periods[2] = t.column_periods[1]
    elif fault == "unaligned":
        t.rows[1].alignment_status = "ambiguous"
    elif fault == "foreign_page":
        t.rows[-1].page = 77
    elif fault == "nested":
        t.rows[1].indent_level = 1
    elif fault == "subgroup":
        t.rows[1].is_section_header = True
    elif fault == "prior_total":
        t.rows[1].is_subtotal = True
    elif fault == "continuation":
        t.continued_from = "other"
    elif fault == "missing_display":
        del case.rows[obs.id]
    elif fault == "detached":
        case.page.text = case.page.text.replace("Total", "Another table\nTotal")
    elif fault == "duplicate_block":
        case.page.text += "\n" + case.page.text
    elif fault == "wrong_citation":
        k = case.pair.group_passage
        case.source.spans[k] = (2, 0, 4)
    elif fault == "malformed":
        t.rows[-1].cells.pop()
    elif fault == "nonadditive":
        t.column_types[3] = "percentage"
    elif fault == "deduction":
        t.rows[1].is_deduction = True
    elif fault == "extra_column":
        case.page.text += " 100"
    elif fault == "stale_header":
        t.raw_header_lines[-2] = "2018 2020 2019"
    elif fault == "missing_raw_body":
        t.raw_body_lines = []
    elif fault == "conflicting_basis":
        obs.period_start = "2018-01-01"
    elif fault == "changed_normalized":
        obs.normalized_value = obs.value + 1
    elif fault == "derived":
        obs.fact_type = "derived"
    elif fault == "foreign_origin":
        obs.evidence[0].extraction_method = "narrative"
    elif fault == "percent_tier":
        t.positioned_percent_headers = {2: "%"}
    with pytest.raises(ValueError):
        bind_component(*case.args)


@pytest.mark.parametrize("change", ["1751", "1750.000000000000001", "1750(2)", "1,75,0", "—"])
def test_raw_page_agreement_alone_cannot_establish_a_total(change):
    case = flat()
    t = case.table
    t.raw_cells[-1][1] = t.rows[-1].cells[1] = change
    t.raw_body_lines[-1] = " ".join(t.rows[-1].cells)
    case.page.text = "\n".join([*t.raw_header_lines, *t.raw_body_lines])
    source = ExhibitPassages([dict(page=2, text=case.page.text)])
    with pytest.raises(ValueError, match="amount|sum|reconcile"):
        bind_component(case.pair, source, *case.args[2:])
