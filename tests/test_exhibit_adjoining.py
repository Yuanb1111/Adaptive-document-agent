"""Only an explicitly repeated, independently dated measure may share a closing level."""
from copy import deepcopy
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_graph import branch, graph
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_level_evidence import measures
from tests.test_exhibit_plan import scoped, submit


PRIOR = "Our queue days decreased from 42 days in 2018 to 28 days in\n2019, due to additional staff."
EVENT = "Our queue days decreased to 16 days in 2020"


def adjoining(prior=PRIOR, event=EVENT, *, gap=" ", scope="FY2019 to FY2020", wrapped=False, followup=""):
    label, link, reason = "Queue days", "mainly due to", "local donations"
    text = prior + gap + event + ", " + link + " " + reason + "." + followup
    case = measures(text, source="queue days")
    _, _, evidence, plan, copy = case
    plan["judgment"]["subject"] = label
    copy["judgment"]["wording"].update(body="Can queue days decline further?", mention="queue days")
    driver, = plan["drivers"]
    driver.update(subject=label, scope=scope)
    driver["movement"].update(display_subject=label, anchor=reason, graph=dict(
        event=event, selected=1, branches=[branch(1, 0, "contributes", link, reason)]))
    del copy["driver_1"]["reason"]
    copy["driver_1"].update(emphasis="mainly", phrases=[dict(node=1, phrase=reason)])
    rows = list(evidence.observations.values())[:3]
    cells = [label, *(r.raw_value for r in rows)]
    periods = [r.period for r in rows]
    headers = ["For the year ended December 31,", "2018 2019 2020"]
    lines = [dict(text=headers[0], bbox=[135, 10, 265, 20]),
             *(dict(text=p[-4:], bbox=[x-10, 25, x+10, 35]) for p, x in zip(periods, (100, 200, 300)))]
    original = cells.copy()
    defaults = {}
    if wrapped:
        original[0] += "(2)"
        headers.append("Queue")
        defaults = dict(default_currency="USD", default_unit="currency", default_raw_unit="USD thousand",
                        default_unit_scale=1000, context_label="USD thousand")
    body = " ".join(original).removeprefix("Queue ") if wrapped else " ".join(original)
    table = ExtractedTable(table_id="queue", page=2, headers=["label", *periods], raw_header_lines=headers,
        raw_body_lines=[body], column_types=["label", "amount", "amount", "amount"],
        column_currencies=[None] + (["USD"] if wrapped else [None])*3,
        column_scales=[None] + ([1000] if wrapped else [None])*3,
        column_periods=[None, *periods], rows=[TableRow(cells=cells, page=2)],
        raw_cells=[original], bbox=(0, 100, 350, 160), **defaults)
    evidence.pages.extend([DocumentPage(page_number=1, text=text),
        DocumentPage(page_number=2, text="\n".join([*headers, body]), text_blocks=[dict(lines=lines)],
                     tables=[table], raw_tables=[table.model_copy(deep=True)])])
    for col, row in enumerate(rows, 1):
        witness = row.evidence[0].model_copy(update=dict(page=2, text=row.raw_value, table_id="queue",
            row_label=label, column_label=row.period, extraction_method="digital_table"))
        evidence.observations[row.id] = row.model_copy(update=dict(metric_original=label, metric_canonical=label,
            unit_family="days", normalized_unit="days", normalized_value=row.value, period_basis="FY",
            period_type="fiscal_year", source_table=table.context_label, row_id=0, column_id=col, table_id="queue",
            dimensions={"table_context": table.context_label} if wrapped else {}, evidence=[witness]))
    evidence.result.observations = list(evidence.observations.values())
    evidence.result.document.pages = evidence.pages
    return scoped(case)


@pytest.mark.parametrize("wrapped", [False, True])
def test_previous_endpoint_is_reused_without_transferring_its_cause(wrapped):
    case = adjoining(wrapped=wrapped)
    original = deepcopy(case[3])
    checked = verify(case)
    series = checked.series
    assert [v.raw for v in series.levels] == ["42", "28", "16"]
    assert series.preceding.text == PRIOR and series.selected == checked.levels == series.levels[1:]
    assert checked.causal.event.text == EVENT and checked.causal.reason.text == "local donations"
    assert [r.text for r in series.qualifiers] == ["2019", "2020"]
    for level in series.levels:
        for ref in (level.source_name, level.source_amount, level.source_period):
            assert case[0].pages[ref.page][ref.start:ref.end] == ref.text
    assert checked.levels[0].source_amount.end < checked.causal.event.start < checked.levels[1].source_amount.start
    page, facts = submit(case, native=True)
    restored = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert restored.plan.model_dump() == original and restored.project() == page.declaration
    driver, = facts.drivers
    owner = driver._source_fact
    assert owner.change.attribution.series == series
    assert "additional staff" not in driver.description and "local donations" in driver.description
    evidence = case[2]
    validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)
    stale = replace(owner.change.attribution, series=replace(series, first=0))
    driver._source_fact = replace(owner, change=replace(owner.change, attribution=stale))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, evidence.observations, evidence.pages)


@pytest.mark.parametrize("old,new", [
    ("Our", "Their"), ("Our", "Their adjusted"), ("Our", "Projected"), ("Our", "Our regional"),
    ("decreased", "increased"), ("decreased", "never decreased"), ("42 days", "41 days"),
    ("28 days", "28.0 days"), ("2019", "2018"), ("2018", "2017"), ("28 days", "28 hours"),
    ("28 days", "USD 28 days"), ("to 28", "and handling time decreased to 28"),
])
def test_previous_level_needs_its_own_unit_date_and_direction(old, new):
    with pytest.raises(ValueError):
        verify(adjoining(prior=PRIOR.replace(old, new)))


@pytest.mark.parametrize("gap", ["\n\n", " A different process began. ", " Support costs rose. "])
def test_no_unrelated_intervening_sentence_or_paragraph(gap):
    with pytest.raises(ValueError):
        verify(adjoining(gap=gap))


@pytest.mark.parametrize("tail", [
    " but the 2019 figure was subsequently restated to 31", " after a revision",
    " but the 2019 figure is not comparable with 2020", " with a restatement in 2019",
    " during the 2018 reporting year", " with queue days unchanged", " and a further reduction to 27",
])
def test_intervening_revisions_and_unverified_figures_cannot_supply_an_opening_level(tail):
    with pytest.raises(ValueError):
        verify(adjoining(prior=PRIOR[:-1] + tail + "."))


def test_the_earlier_cause_can_name_its_own_year_without_taking_the_later_year():
    checked = verify(adjoining(prior=PRIOR[:-1] + " in 2019."))
    assert checked.causal.reason.text == "local donations"


@pytest.mark.parametrize("followup", [
    " This decrease was partly offset by local grants.", " This was also due to new awards.",
])
def test_a_resumed_attribution_cannot_be_silently_omitted(followup):
    with pytest.raises(ValueError):
        verify(adjoining(followup=followup))


@pytest.mark.parametrize("field", ["period_start", "period_end", "as_of_date"])
def test_the_prior_opening_level_must_belong_to_the_same_verified_fiscal_calendar(field):
    case = adjoining()
    observations = case[2].observations
    opening = next(iter(observations.values()))
    observations[opening.id] = opening.model_copy(update={field: "2031-01-01"})
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("conflict", ["USD million", "(%)", "hours", "percent", "in weeks"])
def test_a_competing_unit_in_both_tables_and_on_the_original_page_still_blocks_the_claim(wrapped, conflict):
    case = adjoining(wrapped=wrapped)
    page = case[2].pages[1]
    for table in (*page.tables, *page.raw_tables):
        table.raw_header_lines.insert(2, conflict)
    page.text = page.text.replace("2018 2019 2020\n", "2018 2019 2020\n" + conflict + "\n")
    with pytest.raises(ValueError, match="header"):
        verify(case)


@pytest.mark.parametrize("old,new", [
    ("Our", "Its"), ("Our", "Our other"), ("16 days", "16%"), ("2020", "2019"),
    ("decreased", "may have decreased"), ("16 days", "15 days"), ("2020", "2020 for another region"),
])
def test_closing_event_must_be_independently_verified(old, new):
    with pytest.raises(ValueError):
        verify(adjoining(event=EVENT.replace(old, new)))


@pytest.mark.parametrize("edit", ["prior_cause", "clipped_prior", "wrong_scope", "lost_start", "other_entity"])
def test_no_reassignment_of_author_scope_evidence_or_reason(edit):
    case = adjoining(scope="FY2018 to FY2020" if edit == "wrong_scope" else "FY2019 to FY2020")
    move = case[3]["drivers"][0]["movement"]
    if edit == "prior_cause":
        graph(case)["branches"][0].update(reason="additional staff", link="due to")
        move["anchor"] = "additional staff"
    elif edit == "clipped_prior":
        move["evidence"] = move["evidence"].split("to 28")[1]
    elif edit in {"lost_start", "other_entity"}:
        cells = case[2].observations
        start = next(iter(cells.values()))
        if edit == "lost_start":
            del cells[start.id]
        else:
            cells[start.id] = start.model_copy(update={"entity": "Other"})
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("fault", ["scale", "currency", "unit_header", "raw", "row", "value", "witness", "line"])
def test_wrapped_name_does_not_override_a_conflicting_unit_or_printed_cell(fault):
    case = adjoining(wrapped=True)
    page = case[2].pages[1]
    for table in (*page.tables, *page.raw_tables):
        if fault == "scale":
            table.column_scales[2] = 10
        elif fault == "currency":
            table.column_currencies[1] = "EUR"
        elif fault == "unit_header":
            table.raw_header_lines.insert(2, "USD million")
        elif fault == "raw":
            table.raw_cells[0][2] = "29"
        elif fault == "row":
            table.rows[0].cells[1] = "43"
    if fault == "unit_header":
        page.text = page.text.replace("Queue\n", "USD million\nQueue\n")
    elif fault == "value":
        page.text = page.text.replace("28", "29")
    elif fault == "witness":
        next(iter(case[2].observations.values())).evidence[0].text = "43"
    elif fault == "line":
        page.text = page.text.replace("28 16", "28\n16")
    with pytest.raises(ValueError):
        verify(case)
