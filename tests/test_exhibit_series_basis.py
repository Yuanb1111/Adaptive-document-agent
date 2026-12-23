"""A reported basis must retain each physical level without asserting a direction."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit, period_facts
from adaptive_document_agent.agent.exhibit_plan import plan_schema, validate_plan
from adaptive_document_agent.agent.chart_interpretation import ChartInterpretation
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from tests.test_exhibit_plan import sample, submit


REASON = "local donations from volunteers"
TEXT = ("For the years ended June 30, 2018, 2019 and 2020, we recorded project grants of "
        "USD 1.0 million, USD 2.0 million and USD 3.0 million, respectively, resulting from "
        + REASON + ".")


def basis(text=TEXT, *, wrapped=False):
    _, catalog, evidence, plan, copy = sample()
    source = ExhibitPassages([dict(page=1, text=text)])
    rows = list(evidence.observations.values())[:3]
    label = "Project grants"
    headers = ["Year ended June 30,", "2018 2019 2020"]
    periods = [r.period for r in rows]
    cells = [label, *(r.raw_value for r in rows)]
    body = [" ".join(cells)]
    if wrapped:
        body = ["Project", body[0].removeprefix("Project ")]
    lines = [dict(text=headers[0], bbox=[135, 10, 265, 20]),
             *(dict(text=p[-4:], bbox=[x-10, 25, x+10, 35]) for p, x in zip(periods, (100, 200, 300)))]
    table = ExtractedTable(table_id="grants", page=2, headers=["label", *periods],
        raw_header_lines=headers, raw_body_lines=body, raw_cells=[cells],
        column_types=["label", "amount", "amount", "amount"], column_periods=[None, *periods],
        column_currencies=[None, "USD", "USD", "USD"], column_scales=[None, 1000, 1000, 1000],
        rows=[TableRow(cells=cells, page=2)], bbox=(0, 100, 350, 160))
    evidence.pages.extend([DocumentPage(page_number=1, text=text),
        DocumentPage(page_number=2, text="\n".join([*headers, *body]), text_blocks=[dict(lines=lines)],
                     tables=[table], raw_tables=[table.model_copy(deep=True)])])
    for col, row in enumerate(rows, 1):
        witness = row.evidence[0].model_copy(update=dict(page=2, text=row.raw_value, table_id="grants",
            row_label=label, column_label=row.period, extraction_method="digital_table"))
        evidence.observations[row.id] = row.model_copy(update=dict(
            unit_family="currency", normalized_unit="currency", normalized_value=row.value, period_basis="FY",
            period_type="fiscal_year", row_id=0, column_id=col, table_id="grants",
            dimensions={"column_role": "amount"}, evidence=[witness]))
    evidence.result.observations = list(evidence.observations.values())
    evidence.result.document.pages = evidence.pages
    evidence.endpoints["a"].clear()
    catalog["driver_periods"] = driver_periods(evidence.result, [r.id for r in rows], [],
                                               evidence=evidence.endpoints["a"])
    plan["drivers"] = [dict(subject=label, scope=dict(kind="context"), movement=None, passages=["p1.1"],
                      relation=dict(kind="series_basis", source_link="resulting from", reason=REASON,
                                    anchor="local donations"))]
    copy["driver_1"] = dict(body="reports that project grants reflect local donations.",
                            mention="project grants", link="name")
    return source, catalog, evidence, plan, copy


def check(case):
    source, catalog, evidence, plan, _ = case
    options = catalog["driver_periods"]
    frozen = plan_schema(["a"], fresh=True).model_validate(dict(a=plan))
    return validate_plan(frozen.a, source, options, period_facts(options, evidence.endpoints["a"]),
                         evidence.observations, evidence.pages)


def test_basis_is_an_explicit_fresh_choice_and_reloads_without_extending_the_legacy_wire():
    fresh = plan_schema(["a"], fresh=True)
    legacy = plan_schema(["a"])
    assert {"BasisDriver", "SeriesBasis"} <= fresh.wire_schema()["$defs"].keys()
    assert {"BasisDriver", "SeriesBasis"}.isdisjoint(legacy.wire_schema()["$defs"])
    plan = basis()[3]
    submitted = fresh.model_validate(dict(a=plan)).a
    stored = legacy.model_validate_json(fresh(a=submitted).model_dump_json()).a
    assert submitted.ordered().model_dump() == stored.model_dump() == plan


@pytest.mark.parametrize("native,wrapped", [(False, True), (True, False)])
def test_whole_series_keeps_original_reason_and_never_becomes_a_comparison(native, wrapped):
    case = basis(wrapped=wrapped)
    source, catalog, evidence, plan, _ = case
    assert not check(case)
    page, facts = submit(case, native=native)
    assert page.authorship.plan.model_dump() == plan
    explanation, = facts.explanations
    assert explanation.relation == "reported_context" and not explanation.change
    assert explanation.evidence[0].text == TEXT
    saved = ChartInterpretation.model_validate_json(page.model_dump_json())
    def compile_saved():
        return compile_exhibit(saved, source, catalog["driver_periods"], evidence.endpoints["a"],
                               observations=evidence.observations, pages=evidence.pages)
    assert compile_saved().record() == facts.record()
    saved.authorship.plan.drivers[0].relation.reason = "donations"
    with pytest.raises(ValueError):
        compile_saved()


@pytest.mark.parametrize("old,new", [
    ("2018, ", ""), ("2019", "2017"), ("2018, 2019", "2019, 2018"),
    ("June 30", "June 29"), ("USD 1.0", "GBP 1.0"), ("2.0", "2.5"),
    ("USD 2.0 million ", ""), ("3.0 million", "3.0 billion"),
    ("respectively, ", ""), ("recorded", "forecast"), ("recorded", "did not record"),
    ("project grants", "our restricted grants"), ("recorded", "increased"),
    ("resulting from", "not resulting from"), ("resulting from", "independent of"),
    ("volunteers", "volunteers but excluding loans"), ("volunteers", "volunteers in 2020"),
    ("resulting from", "resulting\n\nfrom"), ("volunteers", "volunteers, partly offset by expenses"),
    ("volunteers.", "volunteers. This was partly offset by expenses."),
])
def test_no_spliced_changed_or_qualified_source_claim(old, new):
    with pytest.raises(ValueError):
        check(basis(TEXT.replace(old, new)))


@pytest.mark.parametrize("field,bad", [
    ("source_link", "from"), ("reason", "local donations"), ("anchor", "volunteers"),
    ("anchor", "local fees"), ("reason", "new funding"), ("source_link", "caused by"),
    ("scope", dict(kind="comparison", option="foreign")),
    ("subject", "Other grants"), ("passages", ["p1.1", "p1.1"]), ("movement", {}),
])
def test_declared_basis_must_retain_its_local_source_and_context(field, bad):
    case = basis()
    row, = case[3]["drivers"]
    (row if field in row else row["relation"])[field] = bad
    with pytest.raises(ValueError):
        check(case)


@pytest.mark.parametrize("field,bad", [
    ("metric_original", "Other grants"), ("period", "FY2021"), ("column_id", 3),
    ("unit_scale", 1), ("currency", "CAD"), ("row_id", 1), ("raw_value", "2222"),
    ("normalized_value", 0), ("period_end", "2019-12-31"), ("validation_status", "invalid"),
])
def test_intermediate_values_have_their_own_cell_evidence(field, bad):
    case = basis()
    rows = case[2].observations
    key = list(rows)[1]
    rows[key] = rows[key].model_copy(update={field: bad})
    with pytest.raises(ValueError):
        check(case)


@pytest.mark.parametrize("field", ["page", "row", "header", "grid", "column", "snapshot"])
def test_no_detached_table_or_changed_grid(field):
    case = basis(wrapped=True)
    page = case[2].pages[1]
    table = page.tables[0]
    if field == "page":
        page.text = page.text.replace("2000", "9000")
    elif field == "row":
        table.rows[0].cells[2] = "9000"
    elif field == "header":
        table.raw_header_lines[0] = "Year ended June 29,"
    elif field == "grid":
        table.raw_cells[0][2] = "9000"
    elif field == "column":
        table.column_types[2] = "percentage"
    else:
        page.raw_tables.clear()
    with pytest.raises(ValueError):
        check(case)


@pytest.mark.parametrize("body", [
    "reports that higher project grants reflect local donations.",
    "reports that project grants increased due to local donations.",
    "reports that project grants reflect other donations.",
    "reports that project grants reflect local donations in 2020.",
    "reports that project grants do not reflect local donations.",
])
def test_context_cannot_be_rewritten_as_a_direction_or_different_reason(body):
    case = basis()
    proof = deepcopy(case[3])
    case[4]["driver_1"]["body"] = body
    with pytest.raises(LLMResponseError):
        submit(case)
    assert case[3] == proof
