"""A printed closing level belongs to just one dated, independently verified observation."""
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_graph import branch
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_level_evidence import measures
from tests.test_exhibit_plan import scoped, submit


LABEL = "Local orders processing days"
PRIOR = "Our local orders processing days fell from 42 days in 2018 to 28 days in 2019."
SUBJECT = "Our local order processing days"
LEVEL = "decreased to 16 days in 2020"


def disclosure(*, prior=PRIOR, subject=SUBJECT, label=LABEL, level=LEVEL, gap=" ", wrapped=True,
               ending=".", unit="days", terminal=True):
    event = f"{subject} {level}"
    link, reason = "mainly due to", "local donations"
    text = f"{prior}{gap if prior else ''}{event}, {link} {reason}{ending}"
    case = measures(text, source=" ".join(subject.split()), unit=unit)
    _, _, evidence, plan, copy = case
    plan["judgment"]["subject"] = label
    copy["judgment"]["wording"].update(body=f"Can {label} decline further?", mention=label)
    driver, = plan["drivers"]
    driver.update(subject=label, scope="FY2020")
    driver["movement"].update(display_subject=label, anchor=reason, graph=dict(
        event=event, selected=1, branches=[branch(1, 0, "contributes", link, reason + ("." if terminal else ""))]))
    del copy["driver_1"]["reason"]
    copy["driver_1"].update(emphasis="mainly", phrases=[dict(node=1, phrase=reason)])
    rows = list(evidence.observations.values())[:3]
    periods = [r.period for r in rows]
    cells = [label, *(r.raw_value for r in rows)]
    printed = [label + "(2)", *cells[1:]]
    headers = ["Year ended December 31,", "2018 2019 2020"]
    lines = [dict(text=headers[0], bbox=[135, 10, 265, 20]),
             *(dict(text=p[-4:], bbox=[x-10, 25, x+10, 35]) for p, x in zip(periods, (100, 200, 300)))]
    body = " ".join(printed)
    if wrapped:
        prefix, body = body.split(" ", 1)
        headers.append(prefix)
    table = ExtractedTable(table_id="orders", page=1, headers=["label", *periods], raw_header_lines=headers,
        raw_body_lines=[body], column_types=["label", "amount", "amount", "amount"],
        column_currencies=[None]*4, column_scales=[None]*4, column_periods=[None, *periods],
        rows=[TableRow(cells=cells, page=1)], raw_cells=[printed], bbox=(0, 100, 350, 160))
    evidence.pages.append(DocumentPage(page_number=1, text="\n".join([text, "", *headers, body]),
        text_blocks=[dict(lines=lines)], tables=[table], raw_tables=[table.model_copy(deep=True)]))
    for col, row in enumerate(rows, 1):
        proof = row.evidence[0].model_copy(update=dict(page=1, text=row.raw_value, table_id=table.table_id,
            row_label=label, column_label=row.period, extraction_method="digital_table"))
        evidence.observations[row.id] = row.model_copy(update=dict(metric_original=label, metric_canonical=label,
            unit_family=unit, normalized_unit=unit, normalized_value=row.value, period_basis="FY",
            period_type="fiscal_year", row_id=0, column_id=col, table_id=table.table_id,
            dimensions={"column_role": "amount"}, evidence=[proof]))
    evidence.result.observations = list(evidence.observations.values())
    evidence.result.document.pages = evidence.pages
    return scoped(case)


@pytest.mark.parametrize("native,wrapped,terminal", [(True, True, True), (False, False, False)])
def test_only_the_explicit_single_level_survives_reload_and_publication(native, wrapped, terminal):
    case = disclosure(subject=SUBJECT.replace("order ", "order\n"), wrapped=wrapped, terminal=terminal)
    movement = verify(case)
    assert not movement.levels and not movement.series and not movement.delta
    period = movement.period
    point = period.endpoint
    assert movement.rows == (point.observation,)
    assert point.raw == "16" and point.period == "FY2020"
    assert point.source_name.text == "Our local order\nprocessing days"
    assert point.source_amount.text == "16 days" and point.source_period.text == "2020"
    for span in (point.source_name, point.source_amount, point.source_period):
        assert case[2].pages[span.page-1].text[span.start:span.end] == span.text
    page, facts = submit(case, native=native)
    saved = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert saved.plan.model_dump() == case[3] and saved.project() == page.declaration
    driver, = facts.drivers
    owner = driver._source_fact
    assert owner.change.period == period and owner.change.subject == LABEL
    validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)
    wrong = replace(period, endpoint=replace(point, source_amount=point.source_period))
    driver._source_fact = replace(owner, change=replace(owner.change, period=wrong))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)


@pytest.mark.parametrize("unit,label,suffix", [
    ("percent", "Local completion rate", "%"), ("multiple", "Regional coverage ratio", " times"),
    ("days", "Batch shipping time", " days"),
])
def test_matching_subject_can_use_its_own_typed_level_without_prior_prose(unit, label, suffix):
    case = disclosure(prior="", label=label, subject="The " + label.lower(), unit=unit,
                      level=f"fell to 16{suffix} in 2020")
    assert verify(case).period.endpoint.source_amount.text == "16" + suffix


@pytest.mark.parametrize("level", [
    "increased to 16 days in 2020", "declined in 2020", "fell to 16 in 2020", "fell to 16% in 2020",
    "fell to 16.0 days in 2020", "fell to 17 days in 2020", "fell by 16 days in 2020",
    "fell to about 16 days in 2020", "fell to 16 days in 2019", "fell to 16 days in the first half of 2020",
    "fell from 28 days to 16 days in 2020", "fell to 16 days by 2020", "fell to 16 days excluding returns in 2020",
    "fell to 16 days in 2020 and 2021", "could have fallen to 16 days in 2020",
])
def test_unverified_level_or_period_cannot_use_the_previous_series(level):
    with pytest.raises(ValueError):
        verify(disclosure(level=level))


@pytest.mark.parametrize("prior", [
    "", PRIOR.replace("Our", "The"), PRIOR.replace("Our", "Their"), PRIOR.replace("orders", "order"),
    PRIOR.replace("local", "regional"), PRIOR.replace("42", "43"), PRIOR.replace("28 days", "28%"),
    PRIOR.replace("2018", "2019"), PRIOR.replace("fell", "rose"), PRIOR.replace("fell", "may have fallen"),
    PRIOR + " Another activity was excluded.", PRIOR[:-1] + ", due to revised figures.",
])
def test_variant_requires_the_immediately_adjacent_verified_series(prior):
    with pytest.raises(ValueError):
        verify(disclosure(prior=prior))


@pytest.mark.parametrize("subject", [
    "Our local purchase processing days", "Their local order processing days", "Our local order processing day",
    "Our adjusted local order processing days", "Our local order processing costs", "Our regional order processing days",
])
def test_neither_aliases_nor_unrelated_populations_are_inflections(subject):
    with pytest.raises(ValueError):
        verify(disclosure(subject=subject))


@pytest.mark.parametrize("field,value", [
    ("raw_value", "15"), ("value", 15), ("normalized_value", 15), ("unit", "multiple"),
    ("unit_family", "percent"), ("unit_scale", 1000), ("currency", "USD"), ("column_id", None),
    ("table_id", None), ("row_id", None), ("evidence", []), ("period_end", "2020-03-31"),
    ("entity", "Affiliate"), ("category_dimensions", {"region": "west"}), ("anomaly_notes", ["unresolved"]),
])
def test_a_matching_sentence_cannot_override_the_physical_observation(field, value):
    case = disclosure()
    oid, = verify(case).rows
    rows = case[2].observations
    rows[oid] = rows[oid].model_copy(update={field: value})
    with pytest.raises(ValueError):
        verify(case)


def test_another_metric_with_the_literal_prose_name_makes_the_choice_ambiguous():
    case = disclosure()
    oid, = verify(case).rows
    rows = case[2].observations
    rows["other"] = rows[oid].model_copy(update=dict(id="other", table_id="other", metric_original=SUBJECT[4:]))
    with pytest.raises(ValueError, match="competing"):
        verify(case)


@pytest.mark.parametrize("short", [SUBJECT[4:], LABEL, "order processing days"])
def test_shortening_the_source_name_cannot_bypass_corroboration(short):
    case = disclosure(prior="")
    case[3]["drivers"][0]["movement"]["source_subject"] = short
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("short", [False, True])
def test_the_same_event_can_witness_a_determiner_and_a_linked_relative_clause(short):
    case = disclosure(ending=", for which local partners provide matching funds.", terminal=False)
    move = case[3]["drivers"][0]["movement"]
    if short:
        move["source_subject"] = SUBJECT[4:]
    move["graph"]["branches"].append(
        branch(2, 0, "contributes", "mainly due to", "which local partners provide matching funds"))
    proof = verify(case)
    assert proof.causal.explicit_subject == move["source_subject"]
    assert proof.period.endpoint.source_amount.text == "16 days"
    assert proof.causal.graph.branches[0].link == proof.causal.graph.branches[1].link
    move["graph"]["branches"].pop()
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("gap", [", except for ", ", only ", ", partly offset by ", ", for other customers "])
def test_a_shared_link_cannot_skip_an_intervening_qualification(gap):
    case = disclosure(ending=gap + "which local partners support.", terminal=False)
    move = case[3]["drivers"][0]["movement"]
    move["graph"]["branches"].append(
        branch(2, 0, "contributes", "mainly due to", "which local partners support"))
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("fault", ["page", "body", "raw", "header", "annotation", "prior", "anchor", "reason"])
def test_measured_event_does_not_bypass_row_or_cause_checks(fault):
    case = disclosure()
    page = case[2].pages[0]
    movement = case[3]["drivers"][0]["movement"]
    if fault == "page":
        page.text = page.text.replace("28 16", "28 18")
    elif fault == "body":
        page.tables[0].raw_body_lines = []
    elif fault == "raw":
        page.raw_tables[0].raw_cells[0][3] = "15"
    elif fault == "header":
        page.text = page.text.replace("2018 2019 2020", "2018 2019 2021")
    elif fault == "annotation":
        page.text = page.text.replace("(2)", "(3)")
    elif fault == "prior":
        movement["evidence"] = movement["evidence"].removeprefix(PRIOR + " ")
    elif fault == "anchor":
        movement["anchor"] = "processing days"
    else:
        movement["graph"]["branches"][0]["reason"] = "local"
        movement["anchor"] = "local"
    with pytest.raises(ValueError):
        verify(case)
