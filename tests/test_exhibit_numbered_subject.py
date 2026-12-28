"""An identifier in a printed label never becomes a free-standing source amount."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent import retained_analysis
from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.chart_exhibit_evidence import DisplayEvidence
from adaptive_document_agent.agent.chart_interpretation import ChartInterpretation, _raw_rows, chart_interpretation_selection
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_plan import Authorship
from adaptive_document_agent.agent.exhibit_subject import title_view, verified_message_view
from adaptive_document_agent.agent.presentation_insight_recovery import _numeric_support
from adaptive_document_agent.agent.retained_page_sources import BoundAuthoredContext, bound_message_horizons, page_bindings
from adaptive_document_agent.models import DocumentPage, DocumentProfile, ExtractedTable, TableRow
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_topic_coverage_review import _observation


NAME = "Regional class-7 depots"
LIMIT = "Members have a registration window of up to 21 days."
DISPLAY = DisplayEvidence((), "", "")


def case(name=NAME, *, wrap=True):
    printed = name.rsplit(" ", 1)
    line = ("\n\n   " if wrap else " ").join(printed) + "    153   249"
    cells = [name, "153", "249"]
    periods = ["FY2017", "FY2018"]
    table = ExtractedTable(table_id="source", page=3, headers=["Measure", *periods],
        column_periods=[None, *periods], column_types=["label", "count", "count"],
        raw_cells=[cells.copy()], raw_body_lines=[line.splitlines()[-1]], rows=[TableRow(page=3, cells=cells)])
    pages = [DocumentPage(page_number=3, text=line, tables=[table], raw_tables=[table.model_copy(deep=True)]),
             DocumentPage(page_number=4, text=LIMIT)]
    source_pages = [dict(page=p.page_number, text=p.text) for p in pages]
    source = ExhibitPassages(source_pages)
    items = []
    for col, period in enumerate(periods, 1):
        obs = _observation(name, period, int(cells[col]), page=3)
        obs.column_id, obs.row_id = col, 0
        obs.evidence[0].text, obs.evidence[0].column_label = cells[col], period
        items.append(obs)
    primary = {o.id for o in items}
    insight = NS(id="network", kind="evidence")
    result = NS(document=NS(sha256="test", pages=pages), observations=items, insights=[insight],
                validation_warnings=[], analysis_plan=[], analysis_results=[], profile=DocumentProfile())
    context = dict(profile={}, selection_capacity=1, unavailable_findings=[], source_pages=source_pages,
        source_rows=[dict(id=r.id, table_id=r.table_id, amount_literal=r.raw_value) for r in items],
        findings=[dict(insight=dict(id=insight.id, narrative="Access", implication=None, watch_item=None,
                                    driver=None), selectable=True, observation_ids=sorted(primary))])
    endpoints = {}
    options = driver_periods(result, primary, evidence=endpoints)
    plan = dict(judgment=dict(subject=name, role="risk_test", passages=[k for k in source if k.startswith("p3.")]),
                qualification=dict(subject="Members", role="uncertainty", contrast=None, passages=["p4.1"]),
                drivers=[])
    wording = dict(judgment=dict(wording=dict(body=f"Can {name} maintain coverage?", mention=name, link="name"),
                                 arguments=[]),
                   qualification=dict(wording=dict(body=LIMIT, mention="Members", link="name"),
                       modifiers=[dict(role="duration_limit", phrase="registration window of up to 21 days",
                                       passage="p4.1")]))
    return NS(result=result, primary=primary, options=options, endpoints=endpoints, plan=plan, wording=wording,
              source=source, obs={o.id: o for o in items}, rows=_raw_rows(result, primary),
              context=context, page=pages[0], table=table, insight=insight)


def compile_case(c):
    auth = Authorship.model_validate(dict(plan=c.plan, wording=c.wording))
    item = ChartInterpretation(finding="f1", authorship=auth, **auth.project().copy_fields())
    facts = compile_exhibit(item, c.source, c.options, c.endpoints, observations=c.obs,
                            pages=c.result.document.pages, primary=c.primary)
    return item, facts


@pytest.mark.parametrize("name,wrap", [(NAME, True), ("Band-34 applicants", False), ("District-5 schools", True)])
def test_label_and_duration_are_separate_occurrences_in_the_unchanged_copy(name, wrap):
    c = case(name, wrap=wrap)
    item, facts = compile_case(c)
    proof = facts.decision.numbered_subject
    assert proof.source.text == c.page.text == c.page.text[proof.source.start:proof.source.end]
    assert [(e.column, e.raw) for e in proof.cells] == [(1, "153"), (2, "249")]
    assert len(facts.decision.evidence) == (2 if wrap else 1)
    message = DISPLAY.bind(item, c.rows, facts).message(facts.narrative)
    assert message == c.wording["judgment"]["wording"]["body"] + " " + LIMIT
    assert DISPLAY.bind(item, c.rows).problems
    assert not _numeric_support(name, c.result.observations)
    bound = facts.bound_decision
    checked = verified_message_view(message, bound)
    assert len(checked) == len(message) and not any(c.isdigit() for c in checked)
    assert bound.direction_view(message) == message
    assert title_view(name + " 7", bound) == name + " 7"
    assert facts.record()["authorship"]["wording"] == c.wording
    slide = NS(message=message, id="s")
    context = BoundAuthoredContext(message, [], [LIMIT], bound)
    assert bound_message_horizons(NS(slides=[slide]), {"s": context}) == {"s": checked}
    slide.message += " 7."
    assert not bound_message_horizons(NS(slides=[slide]), {"s": context})
    with pytest.raises(ValueError, match="caption"):
        verified_message_view(message + " " + name, bound)


def test_an_uncited_short_line_cannot_supply_the_start_of_a_label():
    c = case("Area-5 schools")
    item, facts = compile_case(c)
    assert len(facts.decision.evidence) == 1 and facts.decision.evidence[0].text.startswith("schools")
    assert DISPLAY.bind(item, c.rows, facts).problems


@pytest.mark.parametrize("name", ["Band 7 applicants", "Band-7.2 applicants", "Band-7% applicants",
    "Band-7 million applicants", "Year-7 applicants", "March-7 applicants", "Band-2018 applicants",
    "FY2018 applicants", "USD-7 grants", "7-day grants", "Band-7 to 8 applicants", "Band-7 years"])
def test_a_measure_or_period_cannot_be_disguised_even_as_a_complete_row_label(name):
    c = case(name, wrap=False)
    item, facts = compile_case(c)
    assert not facts.decision.numbered_subject
    assert DISPLAY.bind(item, c.rows, facts).problems


@pytest.mark.parametrize("edit", ["name", "alias", "link", "missing_head", "missing_tail", "gap", "duplicate",
    "other_page", "raw_grid", "snapshot", "raw_line", "value", "raw", "column", "period", "unresolved",
    "proof", "no_primary", "other_metric", "extra_number", "extra_amount", "extra_year", "qualification"])
def test_one_fault_cannot_borrow_the_identifier_or_another_fields_proof(edit):
    c = case()
    wording = c.wording["judgment"]["wording"]
    plan = c.plan["judgment"]
    row = c.result.observations[0]
    if edit == "name":
        name = NAME.replace("7", "9")
        plan["subject"] = wording["mention"] = name
        wording["body"] = wording["body"].replace(NAME, name)
    elif edit == "alias":
        wording["mention"] = NAME.split(" ", 1)[1]
    elif edit == "link":
        wording["link"] = "aspect"
    elif edit in {"missing_head", "missing_tail"}:
        plan["passages"].pop(0 if edit == "missing_head" else -1)
    elif edit == "gap":
        c.page.text = c.page.text.replace("\n\n", "\nX")
    elif edit == "duplicate":
        c.page.text += "\n" + c.page.text
    elif edit == "other_page":
        row.evidence[0].page = 4
    elif edit == "raw_grid":
        c.table.raw_cells[0][0] = "Other depots"
    elif edit == "snapshot":
        c.page.raw_tables[0].rows[0].cells[2] = "109"
    elif edit == "raw_line":
        c.table.raw_body_lines[0] += " 9"
    elif edit == "value":
        row.value = row.normalized_value = 999
    elif edit == "raw":
        row.raw_value = "999"
    elif edit == "column":
        row.column_id = 2
    elif edit == "period":
        row.period = "FY2019"
    elif edit == "unresolved":
        c.table.rows[0].alignment_status = "ambiguous"
    elif edit == "proof":
        row.evidence[0].column_label = "FY2018"
    elif edit == "no_primary":
        c.primary.clear()
    elif edit == "other_metric":
        row.metric_original = "Other depots"
    elif edit == "qualification":
        c.wording["qualification"]["wording"]["body"] += " Another 7."
    else:
        extra = {"extra_number": "7", "extra_amount": "153", "extra_year": "FY2017"}[edit]
        wording["body"] = wording["body"].replace("?", f" with {extra}?")
    item, facts = compile_case(c)
    assert DISPLAY.bind(item, c.rows, facts).problems


def test_cannot_reuse_a_compiled_label_with_a_changed_span_or_repeated_display_row():
    c = case()
    item, facts = compile_case(c)
    with pytest.raises(ValueError):
        DISPLAY.bind(item, [c.rows[0]] * 2, facts)
    shifted = replace(facts.decision.mention, start=3)
    with pytest.raises(ValueError):
        DISPLAY.bind(item, c.rows, replace(facts, decision=replace(facts.decision, mention=shifted)))
    for refs in ((), facts.decision.evidence[1:], facts.decision.evidence[:-1]):
        decision = replace(facts.decision, evidence=refs, passage_ids=facts.decision.passage_ids[:len(refs)])
        with pytest.raises(ValueError):
            DISPLAY.bind(item, c.rows, replace(facts, decision=decision))


def test_selection_and_rebinding_rebuild_original_row_and_refuse_stale_page(monkeypatch):
    c = case()
    iid = c.insight.id
    monkeypatch.setattr(retained_analysis, "findings", lambda *a, **kw: {iid: (c.insight, c.primary, None)})
    gateway = strict_gateway(dict(ordered_insight_ids=["f1"], reasons={"f1": "Check access."}),
                             dict(f1=c.plan), dict(f1=c.wording))
    chart_interpretation_selection(gateway, c.result, c.context, {iid: NS(id="chart")})
    record = retained_analysis.selected_record(c.result)
    assert len(gateway.client.calls) == 3 and record["final_presentation_approval"] is False
    selection = retained_analysis.RetainedAnalysisSelection.model_validate(record["selection"])
    page = selection.decisions[0].page
    displays = {iid: (c.result, c.primary)}
    assert page._bound_narrative is None
    with pytest.raises(ValueError):
        page_bindings(page, c.insight, c.primary, c.context, c.result)
    restored_decisions(selection, record, c.context, displays=displays)
    assert page_bindings(page, c.insight, c.primary, c.context, c.result)[:2] == (NAME, page.message)
    altered = deepcopy(record)
    altered["fact_bindings"][iid]["judgment"]["numbered_subject"]["source"]["start"] += 1
    with pytest.raises(ValueError):
        restored_decisions(selection, altered, c.context, displays=displays)
    for field in ("title", "message"):
        changed = page.model_copy(update={field: getattr(page, field) + " " + NAME})
        with pytest.raises(ValueError):
            page_bindings(changed, c.insight, c.primary, c.context, c.result)
    c.page.text += "\n" + c.page.text
    with pytest.raises(ValueError):
        page_bindings(page, c.insight, c.primary, c.context, c.result)


@pytest.mark.parametrize("duration", [False, True])
def test_compiled_theme_and_slide_require_the_exact_title_and_reject_a_borrowed_number(duration):
    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
    from tests.test_retained_source_citations import fixture

    result, _, _ = fixture()
    name = "8 to 14 weeks" if duration else "Regional band-14 grants"
    c = case(name)
    page, = result.document.pages
    rows = result.observations
    headers = ["Fund", *(r.period for r in rows)]
    cells = [name, *(r.raw_value for r in rows)]
    table = ExtractedTable(page=page.page_number, table_id="income", headers=headers,
                           column_periods=[None, *headers[1:]], column_scales=[None, 1000, 1000, 1000],
                           column_currencies=[None, "CNY", "CNY", "CNY"], raw_cells=[cells.copy()],
                           rows=[TableRow(page=page.page_number, cells=cells)])
    page.text = ("RMB in thousands\n\n" + ("Grants cover the program.\n\n" if duration else "")
                 + name.replace(" grants", "\n\n  grants")
                 + "    " + "    ".join(cells[1:]) + "\n\n" + LIMIT)
    page.tables, page.raw_tables = [table], [table.model_copy(deep=True)]
    for col, row in enumerate(rows, 1):
        row.table_id, row.row_id, row.column_id = table.table_id, 0, col
        row.metric_original = name
        row.evidence = [row.evidence[0].model_copy(update=dict(row_label=name, column_label=row.period,
                                                               text=row.raw_value))]
    insight, = result.insights
    insight.title = "Grants increased over the reporting period"
    insight.narrative = "Grants increased from FY2023 to FY2025."
    context = retained_analysis.selection_context(result, source_authoring=True)
    _, first, last, limit = ExhibitPassages(context["source_pages"])
    c.plan["judgment"]["passages"] = [first, last]
    if duration:
        c.plan["judgment"]["subject"] = "Grants"
        c.wording["judgment"]["wording"].update(body="Can Grants maintain coverage?", mention="Grants")
    c.plan["qualification"]["passages"] = [limit]
    c.wording["qualification"]["modifiers"][0]["passage"] = limit
    gateway = strict_gateway(dict(ordered_insight_ids=["f1"], reasons={"f1": "Check access."}),
                             dict(f1=c.plan), dict(f1=c.wording))
    chart_interpretation_selection(gateway, result, context, {insight.id: result.charts[0]})
    plan = retained_analysis.compile_retained_analysis(result)
    slide, = [s for s in plan.slides if s.slide_type == "analysis"]
    assert slide.title == slide.analytical_question == plan.themes[0].title == plan.themes[0].question == name
    assert ("Grants" if duration else "band-14") in slide.message
    assert LIMIT in slide.message and not slide.calculation_ids
    assert PresentationPlanValidator().validate(plan, result) == plan
    for target, field, edit in [(slide, "analytical_question", name + " 14"),
                                (plan.themes[0], "title", "Other band-14 grants"),
                                (slide, "selection_reason", "Grants reached 14.")]:
        original = getattr(target, field)
        setattr(target, field, edit)
        with pytest.raises(ValueError, match="unsupported numeric claims"):
            PresentationPlanValidator().validate(plan, result)
        setattr(target, field, original)
