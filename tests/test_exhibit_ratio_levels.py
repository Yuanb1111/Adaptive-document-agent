"""A bare ratio belongs to its own named and dated pair of displayed cells."""
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_graph import branch, graph
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import scoped, submit


LABEL = "Reserve ratio"
PAIR = "decreased from 1.8 as of June 30, 2018 to 1.2 as of June 30,\n2019"


def comparison(subject="Our reserve ratio", pair=PAIR, *, declared=None, label=LABEL):
    event = f"{subject} {pair}"
    text = (event + ", primarily due to a decrease in reserves resulting from a substantial decrease in\n"
            "local  donations, mainly because sponsors deferred payments. "
            f"Our {label.lower()} remained at 1.2 as of June 30, 2020.")
    case = whole(text, "date")
    _, _, evidence, plan, copy = case
    cells = evidence.observations
    for index, (row, raw) in enumerate(zip(list(cells.values()), ("1.8", "1.2", "1.2", "1.4", "1.1"),
                                            strict=True), 1):
        witness, = row.evidence
        witness = witness.model_copy(update=dict(page=2, row_label=label, text=raw, column_label=row.period))
        dates = dict(period_type="point_in_time", as_of_date=row.period, period_end=None) if index <= 3 else {}
        cells[row.id] = row.model_copy(update=dict(metric_original=label, unit="multiple", raw_unit=None,
            currency=None, unit_scale=1, raw_value=raw, value=float(raw), evidence=[witness], column_id=index,
            unit_family="multiple", normalized_unit="multiple", normalized_value=float(raw), **dates))
    evidence.result.observations = list(cells.values())
    plan["judgment"]["subject"] = label
    copy["judgment"]["wording"].update(body=f"Can the {label} recover?", mention=label)
    driver, = plan["drivers"]
    driver.update(subject=label, scope="2018-06-30 to 2019-06-30")
    branches = [
        branch(1, 0, "contributes", "primarily due to", "a decrease in reserves", "decrease", "reserves"),
        branch(2, 1, "contributes", "resulting from", "a substantial decrease in\nlocal  donations",
               "decrease", "local  donations"),
        branch(3, 2, "contributes", "mainly because", "sponsors deferred payments"),
    ]
    driver["movement"].update(display_subject=label, source_subject=declared or subject,
                              direction="decrease", anchor="local donations",
                              graph=dict(event=event, selected=2, branches=branches))
    del copy["driver_1"]["reason"]
    copy["driver_1"].update(emphasis="primarily", phrases=[
        dict(node=1, phrase="reserves"), dict(node=2, phrase="local donations"),
        dict(node=3, phrase="sponsors deferred payments")])
    return scoped(case)


@pytest.mark.parametrize("subject", ["Our reserve ratio", LABEL])
def test_bare_ratio_keeps_its_own_dated_cells_and_complete_causal_excerpt(subject):
    case = comparison(subject)
    checked = resolved(case)
    _, facts = submit(case, native=True)
    driver, = facts.drivers
    edge = driver._source_fact.change
    text = case[0].pages[1]
    assert edge.attribution.excerpt.text == text
    assert edge.source_comparison.text == graph(case)["event"]
    assert edge.attribution.graph == checked.causal.graph
    assert [b.parent for b in checked.causal.graph.branches] == [0, 1, 2]
    assert (edge.start, edge.end) == checked.levels
    for level, period, raw, date in zip(checked.levels, ("2018-06-30", "2019-06-30"), ("1.8", "1.2"),
                                         ("June 30, 2018", "June 30,\n2019"), strict=True):
        assert (level.period, level.raw, level.value) == (period, raw, float(raw))
        assert (level.source_name.text, level.source_amount.text, level.source_period.text) == (subject, raw, date)
        assert level.source_amount.end < level.source_period.start < edge.source_comparison.end
        for ref in (level.source_name, level.source_amount, level.source_period):
            assert ref.page == 1 and text[ref.start:ref.end] == ref.text
    pages = [NS(page_number=1, text=text)]
    cells = case[2].observations
    validate_published_change(driver, facts.coordinates, cells, pages)
    row = cells[edge.end.observation]
    cells[row.id] = row.model_copy(update={"raw_value": "1.20"})
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, cells, pages)


def test_displayed_unit_and_exact_subject_can_establish_a_multiple_without_a_label_keyword():
    checked = resolved(comparison("The inventory turnover", label="Inventory turnover"))
    assert [level.source_amount.text for level in checked.levels] == ["1.8", "1.2"]


@pytest.mark.parametrize("unit", ["count", "days", "percent"])
def test_an_entire_series_of_other_units_cannot_use_the_bare_decimal_rule(unit):
    case = comparison("Inventory turnover", label="Inventory turnover")
    cells = case[2].observations
    for row in list(cells.values()):
        cells[row.id] = row.model_copy(update=dict(unit=unit, normalized_unit=unit, unit_family=unit))
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("subject", ["Our reserve ratio", LABEL])
@pytest.mark.parametrize("bad", [
    "1.3", "1.20", "-1.2", "+1.2", "(1.2)", "1.2%", "USD 1.2", "1.2 days", "1.2 for deposits",
    "1.4 or 1.2", "", "1.2 as of June 30, 2020 and 1.2",
])
def test_neither_other_quantities_nor_a_later_repeated_level_can_supply_the_closing_cell(subject, bad):
    with pytest.raises(ValueError):
        resolved(comparison(subject, PAIR.replace("1.2", bad)))


@pytest.mark.parametrize("subject", ["Our reserve ratio", LABEL])
@pytest.mark.parametrize("old,new", [
    ("2018", "2017"), ("2019", "2020"), ("2019", "2018"), ("June 30", "June 29"),
    ("from 1.8", "by 1.8"), ("to 1.2", "and the coverage ratio fell to 1.2"),
    ("from 1.8", "from 1.2"), ("from 1.8", "from 1.80"),
])
def test_each_bare_ratio_requires_the_same_local_from_to_path_and_dates(subject, old, new):
    with pytest.raises(ValueError):
        resolved(comparison(subject, PAIR.replace(old, new)))


@pytest.mark.parametrize("subject,declared", [
    ("Our coverage ratio", None), ("Our adjusted reserve ratio", None),
    ("Our adjusted reserve ratio", "reserve ratio"), ("Regional reserve ratio", "reserve ratio"),
    ("Our reserve ratio for deposits", "Our reserve ratio"),
])
def test_matching_numbers_cannot_establish_an_alias_or_trim_the_actual_measure(subject, declared):
    with pytest.raises(ValueError):
        resolved(comparison(subject, declared=declared))


def test_the_graph_cannot_start_inside_a_qualified_source_measure():
    case = comparison("Our adjusted reserve ratio", declared="reserve ratio")
    graph(case)["event"] = "reserve ratio " + PAIR
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("subject", ["Our reserve ratio", LABEL])
@pytest.mark.parametrize("field,value", [
    ("metric_original", "Coverage ratio"), ("unit", "percent"), ("raw_unit", "days"),
    ("currency", "USD"), ("unit_scale", 1000), ("raw_value", "1.20"), ("value", 1.3),
    ("entity", "Another entity"), ("dimensions", {"reporting_basis": "standalone"}),
    ("unit_family", "percentage"), ("evidence", []),
    ("normalized_unit", "percent"), ("normalized_value", 1.3), ("as_of_date", "2019-06-29"),
    ("row_id", 2), ("column_id", 1),
])
def test_a_dimensionless_pair_requires_two_unchanged_multiple_cells(subject, field, value):
    case = comparison(subject)
    cells = case[2].observations
    closing = next(row for row in cells.values() if row.period == "2019-06-30")
    cells[closing.id] = closing.model_copy(update={field: value})
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("field,value", [
    ("text", "1.20"), ("text", "11.2"), ("row_label", "Coverage ratio"), ("column_label", "2019-06-29"),
])
def test_the_physical_cell_must_still_corroborate_the_reported_level(field, value):
    case = comparison()
    cells = case[2].observations
    closing = next(row for row in cells.values() if row.period == "2019-06-30")
    witness, = closing.evidence
    cells[closing.id] = closing.model_copy(update={"evidence": [witness.model_copy(update={field: value})]})
    with pytest.raises(ValueError):
        resolved(case)


def _rewrite(old, new):
    source, catalog, evidence, plan, copy = comparison()
    text = source.pages[1].replace(old, new)
    assert text != source.pages[1]
    plan["drivers"][0]["movement"]["evidence"] = text
    return ExhibitPassages([dict(page=1, text=text)]), catalog, evidence, plan, copy


@pytest.mark.parametrize("clip", [False, True])
def test_a_declared_ratio_cannot_drop_a_nested_source_attribution_even_by_clipping_the_quote(clip):
    case = comparison()
    graph(case)["branches"].pop()
    if clip:
        movement = case[3]["drivers"][0]["movement"]
        movement["evidence"] = movement["evidence"].split(", mainly because")[0]
    with pytest.raises(ValueError, match="missing from the declared comparison"):
        resolved(case)


@pytest.mark.parametrize("tail", [
    ", partly offset by local grants.", ". This was partly offset by local grants.",
    ". This decrease was also due to delayed awards.",
])
def test_clipping_the_excerpt_cannot_hide_an_explicit_continuation(tail):
    case = _rewrite("payments.", "payments" + tail)
    movement = case[3]["drivers"][0]["movement"]
    movement["evidence"] = movement["evidence"].split(tail)[0]
    with pytest.raises(ValueError, match="missing from the declared comparison"):
        resolved(case)


def test_a_declared_offset_in_the_same_statement_retains_its_polarity():
    case = _rewrite("payments.", "payments, partly offset by local grants.")
    graph(case)["branches"].append(branch(4, 0, "offsets", "partly offset by", "local grants"))
    assert resolved(case).causal.graph.branches[-1].role == "offsets"


@pytest.mark.parametrize("hidden", ["gap", "reason", "link"])
def test_a_nested_link_cannot_cross_or_absorb_an_intervening_explanation(hidden):
    case = _rewrite("reserves resulting from", "reserves due\nto losses, resulting from")
    first, second, _ = graph(case)["branches"]
    if hidden == "reason":
        first["reason"] += " due to losses"
    if hidden == "link":
        second["link"] = "due to losses, resulting from"
    with pytest.raises(ValueError, match="attribution"):
        resolved(case)


def test_shared_link_siblings_survive_short_copy_while_a_later_statement_owns_its_own_cause():
    case = _rewrite("payments. Our reserve ratio remained at 1.2 as of June 30, 2020.",
                    "payments and donors withdrew support. Our reserve ratio remained at 1.2 "
                    "as of June 30, 2020 due to stable costs.")
    graph(case)["branches"].append(branch(4, 2, "contributes", "mainly because", "donors withdrew support"))
    phrases = case[4]["driver_1"]["phrases"]
    phrases[2]["phrase"] = None
    phrases.append(dict(node=4, phrase="donors withdrew support"))
    _, facts = submit(case, native=True)
    driver, = facts.drivers
    proof = driver._source_fact.change.attribution
    first, second = proof.graph.branches[2:]
    assert first.link == second.link and first.reason.text == "sponsors deferred payments"
    assert "donors withdrew support" in driver.description and "sponsors" not in driver.description
    assert "due to stable costs" in proof.excerpt.text and "stable costs" not in driver.description
    validate_published_change(driver, facts.coordinates, case[2].observations,
                              [NS(page_number=1, text=case[0].pages[1])])


def _physical_comparison():
    case = comparison()
    source, _, evidence, _, _ = case
    rows = list(evidence.observations.values())[:3]
    amounts = [row.raw_value for row in rows]
    printed = [LABEL + "(9)", *amounts]
    headers = ["label", "column_2", "column_3", "column_4"]
    table = ExtractedTable(table_id="source", page=2, headers=headers,
        column_periods=[None, *(row.period for row in rows)], column_types=["label", "amount", "amount", "amount"],
        column_currencies=[None]*4, column_scales=[None]*4,
        rows=[TableRow(page=2, cells=[LABEL, *amounts], column_periods=[None]*4)],
        raw_cells=[["Operating measures", None, None, None], printed], raw_cells_include_headers=False,
        raw_body_lines=[" ".join(printed)])
    evidence.pages.extend([
        DocumentPage(page_number=1, text=source.pages[1]),
        DocumentPage(page_number=2, text="Operating measures\n    " + "    ".join(printed),
                     tables=[table], raw_tables=[table.model_copy(deep=True)]),
    ])
    for col, row in enumerate(rows, 1):
        witness, = row.evidence
        witness = witness.model_copy(update={"column_label": headers[col]})
        evidence.observations[row.id] = row.model_copy(update=dict(row_id=0, evidence=[witness]))
    evidence.result.observations = list(evidence.observations.values())
    evidence.result.document.pages = evidence.pages
    return case


def test_numeric_footnote_is_part_of_the_original_row_label_and_not_a_level():
    case = _physical_comparison()
    evidence = case[2]
    checked = verify(case)
    assert [(level.raw, level.source_amount.text) for level in checked.levels] == [("1.8", "1.8"), ("1.2", "1.2")]
    _, facts = submit(case, native=True)
    driver, = facts.drivers
    validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
    evidence.pages[1].raw_tables[0].raw_cells[1][2] = "1.20"
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("change", ["missing_page", "wrong_unit_family"])
def test_matching_edits_to_both_endpoints_cannot_validate_each_other(change):
    case = _physical_comparison()
    cells = case[2].observations
    for row in list(cells.values())[:2]:
        witness, = row.evidence
        update = (dict(evidence=[witness.model_copy(update={"page": 99})]) if change == "missing_page"
                  else dict(unit_family="percent"))
        cells[row.id] = row.model_copy(update=update)
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("collection", ["tables", "raw_tables"])
@pytest.mark.parametrize("change", ["label", "amount", "raw_label", "raw_amount", "raw_line", "row_date"])
def test_both_physical_table_copies_must_match_each_level_and_its_row(collection, change):
    case = _physical_comparison()
    table, = getattr(case[2].pages[1], collection)
    if change == "label":
        table.rows[0].cells[0] = "Adjusted reserve ratio"
    elif change == "amount":
        table.rows[0].cells[2] = "1.20"
    elif change == "raw_label":
        table.raw_cells[1][0] = "Adjusted reserve ratio(9)"
    elif change == "raw_amount":
        table.raw_cells[1][2] = "1.20"
    elif change == "raw_line":
        table.raw_body_lines[0] = table.raw_body_lines[0].replace("1.8", "11.8")
    elif change == "row_date":
        table.rows[0].column_periods[2] = "2019-06-29"
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("collection", ["tables", "raw_tables"])
@pytest.mark.parametrize("field,value", [
    ("column_periods", "2019-06-29"), ("column_types", "percentage"),
    ("column_currencies", "USD"), ("column_scales", 1000),
])
def test_a_ratio_requires_matching_physical_column_evidence_in_both_copies(collection, field, value):
    case = _physical_comparison()
    table, = getattr(case[2].pages[1], collection)
    getattr(table, field)[2] = value
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("old,new", [
    ("Reserve ratio", "Adjusted reserve ratio"), ("1.8", "11.8"), ("1.2", "1.20"), ("1.2", "1.2%"),
])
def test_the_table_snapshots_cannot_replace_the_printed_page_line(old, new):
    case = _physical_comparison()
    page = case[2].pages[1]
    page.text = page.text.replace(old, new, 1)
    with pytest.raises(ValueError):
        verify(case)
