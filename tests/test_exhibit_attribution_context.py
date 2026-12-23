"""Full quotations, separate signed totals and the exact owner of an enumerated counterweight."""
from copy import deepcopy
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.models import DocumentPage, ExtractedTable, TableRow
from tests.test_exhibit_comparison_subject import EVENT, comparison
from tests.test_exhibit_component_groups import check, compiled, ordered, run
from tests.test_exhibit_graph import branch
from tests.test_exhibit_graph_components import EFFECT, component
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import scoped, submit
from tests.test_exhibit_series_basis import basis


def clause(event=EVENT, **kwargs):
    case = comparison(event, **kwargs)
    d, = case[3]["drivers"]
    d["subject"] = d["movement"]["display_subject"]
    d["movement"]["graph"]["event"] = event.rstrip(",") + "."
    return case


@pytest.mark.parametrize("native", [True, False])
def test_a_locator_can_end_after_the_clause_but_cannot_edit_the_evidence(native):
    case = clause()
    page, facts = submit(case, native=native)
    movement = page.authorship.plan.drivers[0].movement
    edge = facts.drivers[0]._source_fact.change
    assert movement.graph.event.endswith(".")
    assert edge.source_comparison.text == EVENT[:-1]
    assert edge.attribution.excerpt.text == case[2].pages[0].text
    assert edge.attribution.excerpt.text[len(edge.source_comparison.text)] == ","
    assert len(edge.intermediate) == 1
    validate_published_change(facts.drivers[0], facts.coordinates, case[2].observations, case[2].pages)


@pytest.mark.parametrize("fault", ["evidence", "ellipsis", "short", "middle", "stop", "qualifier", "sign",
                                   "level", "calendar", "rate", "prefix", "join", "ending", "row", "role"])
def test_only_the_final_locator_stop_can_be_outside_the_source(fault):
    changes = {"sign": ("further increased", "further decreased"), "level": ("2.0", "2.1"),
               "calendar": ("2019", "2016"), "rate": ("50.0%", "50.1%"),
               "qualifier": ("2020,", "2020, after adjustment,")}
    opts = {"join": {"join": " but without "}, "prefix": {"prefix": "If approved, "},
            "ending": {"ending": ", excluding additional grants."}}
    event = EVENT.replace(*changes[fault]) if fault in changes else EVENT
    case = clause(event, **opts.get(fault, {}))
    m = case[3]["drivers"][0]["movement"]
    g = m["graph"]
    if fault == "evidence":
        m["evidence"] = m["evidence"].replace("2020,", "2020.")
    elif fault == "ellipsis":
        g["event"] += ".."
    elif fault == "short":
        g["event"] = g["event"].split("2019,")[0] + "2019."
    elif fault == "middle":
        g["event"] = g["event"].replace("2019,", "2019.")
    elif fault == "stop":
        g["event"] = g["event"][:-1] + "!"
    elif fault == "row":
        case[2].pages[1].raw_tables.clear()
    elif fault == "role":
        g["branches"][-1]["role"] = "offsets"
    with pytest.raises(ValueError):
        verify(case)


def attach(evidence, table, original, data, index, prefix="", *, dated=False):
    for col, old in enumerate(original, 1):
        value = data[col]
        number = int(value.strip("()")) * (-1000 if "(" in value else 1000)
        witness = old.evidence[0].model_copy(update=dict(text=value, page=table.page, table_id=table.table_id,
            row_label=data[0], column_label=table.headers[col], extraction_method="digital_table"))
        updated = old.model_copy(update=dict(id=prefix+old.id, row_id=index, column_id=col, metric_original=data[0],
            evidence=[witness], table_id=table.table_id, raw_value=value, value=number, normalized_value=number,
            unit_family="currency", normalized_unit="currency", as_of_date=old.period if dated else None,
            dimensions={"column_role": "amount", "table_context": table.context_label}))
        evidence.observations[updated.id] = updated
    evidence.result.observations = list(evidence.observations.values())


MEASURE = "Research expenses"
CHANGE = ("Our research expenses decreased by 50% from USD 2.0 million for the year ended June 30, 2018 "
          "to USD 1.0 million for the year ended June 30, 2019")
ROOT = "a decrease of USD 0.6 million in field supplies"
OTHER = "a decrease of USD 0.4 million in equipment rental"
CAUSE = "a shift to local partnerships"
LINK = "primarily due to"
NESTED = "as a result of"


def detail_case(event=CHANGE, first=ROOT, last=OTHER, *, link=NESTED, selected=3):
    text = f"{event}, {LINK} (i) {first} {link} {CAUSE}; and (ii) {last}."
    source, catalog, e, plan, copy = basis(text)
    rows = list(e.observations.values())[:3]
    for num, grid, heading in (
        (2, [[MEASURE, "(2000)", "(1000)", "(800)"]], "Operating costs"),
        (3, [["Field supplies", "1200", "600", "500"], ["Equipment rental", "800", "400", "300"],
             ["Total", "2000", "1000", "800"]], MEASURE),
    ):
        pg = e.pages[1].model_copy(deep=True)
        pg.page_number = num
        t = pg.tables[0]
        t.page, t.table_id, t.context_label = num, f"grid-{num}", heading
        t.rows = [TableRow(cells=data, page=num) for data in grid]
        t.raw_cells = deepcopy(grid)
        t.raw_body_lines = [" ".join(d) for d in grid]
        t.raw_header_lines = [f"A breakdown of {heading} for the periods indicated", *t.raw_header_lines[-2:]]
        pg.text = "\n".join([*t.raw_header_lines, *t.raw_body_lines])
        pg.raw_tables = [t.model_copy(deep=True)]
        if num == 2:
            e.pages[1] = pg
            attach(e, t, rows, grid[0], 0)
        else:
            e.pages.append(pg)
            for j in range(2):
                attach(e, t, rows, grid[j], j, f"part{j}-")
    graph = dict(event=event, selected=selected, branches=[
        branch(1, 0, "contributes", LINK, first, "decrease", "field supplies"),
        branch(2, 0, "contributes", LINK, last, "decrease", "equipment rental"),
        branch(3, 1, "contributes", link, CAUSE)])
    plan["drivers"] = [dict(subject=MEASURE, scope="FY2018 to FY2019", passages=["p1.1"],
        relation="reported_cause", movement=dict(source_subject="Our research expenses", display_subject=MEASURE,
        evidence=text, passage="p1.1", window=None, direction="decrease", anchor=CAUSE, graph=graph))]
    copy["driver_1"] = dict(form="statement", link="due to", emphasis="primarily", phrases=[
        dict(node=1, phrase="field supplies"), dict(node=2, phrase="equipment rental"),
        dict(node=3, phrase=CAUSE)])
    return scoped((source, catalog, e, plan, copy))


@pytest.mark.parametrize("native", [True, False])
def test_each_signed_detail_reconciles_and_copy_keeps_the_child_under_its_parent(native):
    case = detail_case()
    v = verify(case)
    assert [c.raw for c in v.details.cells] == ["1200", "600", "800", "400"]
    assert [c.total_raw for c in v.details.cells] == ["2000", "1000"] * 2
    assert [level.raw for level in v.levels] == ["(2000)", "(1000)"]
    _, facts = submit(case, native=native)
    driver, = facts.drivers
    assert "field supplies (due to a shift to local partnerships)" in driver.description
    validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)
    fact = driver._source_fact
    proof = replace(fact.change.attribution, details=replace(v.details, total_row=0))
    driver._source_fact = replace(fact, change=replace(fact.change, attribution=proof))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)


PARENT = ("We had overall funding of USD 5 million as of June 30, 2020, which represented a decrease "
          "of USD 3 million from our overall funding of USD 8 million as of June 30, 2018.")
BRIDGE = "This decrease was primarily due to (i) a reduction in tuition and (ii) lower rebates."
OFFSET = "This was partially offset by"
ITEM = f"(i) {EFFECT} driven by local donations."


def offset_case(head=PARENT, bridge=BRIDGE, item=ITEM, *, link=OFFSET, window=None):
    text = f"{head} {bridge} {link} {item}"
    original = component(text, window=window)
    source, catalog, e, plan, copy = scoped(original)
    part, = plan["drivers"]
    move = part["movement"]
    move.update(evidence=item, source_subject="project grants")
    move["graph"]["event"] = EFFECT
    effect = dict(subject="Overall funding", scope=part["scope"], passages=["p1.1"], movement=None,
                  relation=dict(kind="partly_offsets", passage="p1.1", source_link=link))
    plan["drivers"] = [dict(component=part, effects=[effect])]
    copy["driver_2"] = dict(body="reports that project grants partly offset the decline in overall funding.",
                            mention="overall funding", link="name")
    rows = list(e.observations.values())[:3]
    labels = [r.period for r in rows]
    grid = [["Project grants", "1000", "2000", "3000"], ["Overall funding", "8000", "7500", "5000"]]
    t = ExtractedTable(table_id="grants", page=1, headers=["label", *labels], context_label="Overall funding",
        column_types=["label", "amount", "amount", "amount"], column_periods=[None, *labels],
        column_scales=[None, 1000, 1000, 1000], column_currencies=[None, "USD", "USD", "USD"],
        raw_header_lines=["Funding by period", " ".join(labels)], raw_cells=deepcopy(grid),
        raw_body_lines=[" ".join(r) for r in grid], rows=[TableRow(page=1, cells=d) for d in grid])
    e.pages.append(DocumentPage(page_number=1, text="\n".join([text, *t.raw_header_lines, *t.raw_body_lines]),
                                tables=[t], raw_tables=[t.model_copy(deep=True)]))
    for j in (0, 1):
        attach(e, t, rows, grid[j], j, "whole-" if j else "", dated=True)
    return source, catalog, e, plan, copy


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("parent", [None, PARENT])
def test_same_passage_named_offset_bridges_only_a_verified_continuation(native, parent):
    case = offset_case(window=parent)
    v = check(case, ordered(case[3]))[0]
    assert v.window.text == PARENT and v.delta.text == "USD 2 million"
    parent_proof = v.offset_context
    assert parent_proof.delta.text == "USD 3 million" and parent_proof.contributors.text == BRIDGE
    page, locked = run(case, native)
    assert locked["facts"]["drivers"]["driver_1"]["movement"]["window"] == PARENT
    facts = compiled(case, page)
    item = facts.drivers[0]
    validate_published_change(item, facts.coordinates, case[2].observations, case[2].pages)
    fact = item._source_fact
    proof = replace(fact.change.attribution, offset_context=None)
    item._source_fact = replace(fact, change=replace(fact.change, attribution=proof))
    with pytest.raises(ValueError):
        validate_published_change(item, facts.coordinates, case[2].observations, case[2].pages)


@pytest.mark.parametrize("fault", [
    "wrong focus", "reparent", "omit child", "omit sibling", "sibling sign", "label", "selected part",
    "missing table", "ambiguous table", "source total", "wrong date", "missing snapshot", "header",
    "snapshot", "conflicting total", "conflicting component", "other sign", "unverified cell",
    "rate", "period", "level", "conditional", "role", "amount", "second amount", "unrelated",
])
def test_no_magnitude_or_signed_item_without_independent_support(fault):
    opts = {
        "rate": dict(event=CHANGE.replace("50%", "51%")),
        "period": dict(event=CHANGE.replace("2018", "2017")),
        "level": dict(event=CHANGE.replace("2.0", "2.7")),
        "conditional": dict(event="If approved, " + CHANGE),
        "amount": dict(first=ROOT.replace("0.6", "0.7")),
        "second amount": dict(last=OTHER.replace("0.4", "0.5")),
        "unrelated": dict(link="at the same time as"),
        "wrong focus": dict(selected=1),
    }
    case = detail_case(**opts.get(fault, {}))
    e = case[2]
    p = e.pages[2]
    t = p.tables[0]
    graph = case[3]["drivers"][0]["movement"]["graph"]
    b = graph["branches"]
    if fault == "reparent":
        b[-1]["parent"] = 2
    elif fault == "omit child":
        b.pop()
        graph["selected"] = 1
        case[3]["drivers"][0]["movement"]["anchor"] = b[0]["measure"]
    elif fault == "omit sibling":
        b.pop(1)
    elif fault == "sibling sign":
        b[1]["direction"] = "increase"
    elif fault == "role":
        b[0]["role"] = "offsets"
    elif fault == "label":
        t.context_label = "Program funds"
    elif fault == "selected part":
        b[0]["measure"] = "supplies"
    elif fault == "missing table":
        e.pages.pop()
    elif fault == "ambiguous table":
        e.pages.append(p.model_copy(deep=True))
    elif fault == "source total":
        e.pages[1].text = e.pages[1].text.replace("(2000)", "2000")
    elif fault == "wrong date":
        t.column_periods[1] = "FY2011"
    elif fault == "missing snapshot":
        p.raw_tables.clear()
    elif fault == "header":
        p.text = p.text.replace(MEASURE, "Unrelated services")
    elif fault == "snapshot":
        t.rows[0].cells[1] = "500"
    elif fault == "conflicting total":
        # Changed totals round to the same printed prose amounts.
        for tab in (t, p.raw_tables[0]):
            tab.raw_cells[2][1] = tab.rows[2].cells[1] = "2001"
            tab.raw_body_lines[2] = tab.raw_body_lines[2].replace("2000", "2001")
        p.text = p.text.replace("Total 2000", "Total 2001")
    elif fault in {"conflicting component", "unverified cell", "other sign"}:
        row = next(r for r in e.observations.values() if r.table_id == t.table_id and r.row_id == 1)
        edit = {"conflicting component": dict(currency="EUR"), "unverified cell": dict(evidence=[]),
                "other sign": dict(value=-row.value, normalized_value=-row.value)}[fault]
        e.observations[row.id] = row.model_copy(update=edit)
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("fault", [
    "missing effect", "wrong whole", "wrong period", "wrong link", "role", "parent sign", "parent delta",
    "parent value", "closing date", "forecast", "not resumed", "wrong direction", "dated bridge", "negated",
    "condition", "omitted event", "split paragraph", "counterweight", "partial cause", "wrong component",
    "wrong amount", "wrong unit", "table", "table label", "witness", "wrong column", "snapshot", "body",
    "duplicate row", "basis", "source sign", "extra qualifier", "ambiguous link", "duplicate component",
])
def test_nearby_totals_or_matching_deltas_alone_cannot_authorize_an_offset(fault):
    opts = {
        "parent sign": dict(head=PARENT.replace("decrease", "increase")),
        "parent delta": dict(head=PARENT.replace("3 million", "2 million")),
        "parent value": dict(head=PARENT.replace("8 million", "9 million")),
        "closing date": dict(head=PARENT.replace("2018", "2019")),
        "forecast": dict(head="If approved, " + PARENT),
        "not resumed": dict(bridge=BRIDGE.replace("This decrease", "A decline in fees")),
        "wrong direction": dict(bridge=BRIDGE.replace("decrease", "increase")),
        "dated bridge": dict(bridge=BRIDGE.replace("tuition", "tuition as of June 30, 2017")),
        "negated": dict(bridge=BRIDGE.replace("was", "was not")),
        "condition": dict(bridge="Only if approved, " + BRIDGE),
        "omitted event": dict(bridge=BRIDGE + " Other programs reported a decrease."),
        "split paragraph": dict(bridge=BRIDGE + "\n\n"),
        "counterweight": dict(link="This was driven by"),
        "wrong amount": dict(item=ITEM.replace("2 million", "3 million")),
        "wrong unit": dict(item=ITEM.replace("USD", "EUR")),
        "extra qualifier": dict(item=ITEM.replace("driven", "excluding taxes, driven")),
        "ambiguous link": dict(bridge=BRIDGE.replace("lower rebates", "lower rebates " + OFFSET)),
        "duplicate component": dict(item=ITEM[:-1] + "; and (ii) " + EFFECT + " due to advertising."),
    }
    case = offset_case(**opts.get(fault, {}))
    group = case[3]["drivers"][0]
    part, effect = group["component"], group["effects"][0]
    e = case[2]
    pg = e.pages[0]
    if fault == "missing effect":
        case[3]["drivers"] = [part]
    elif fault == "wrong whole":
        effect["subject"] = "Project loans"
    elif fault == "wrong period":
        effect["scope"] = dict(kind="context")
    elif fault == "wrong link":
        effect["relation"]["source_link"] = "offset by"
    elif fault == "role":
        effect["relation"]["kind"] = "contributes_to"
    elif fault == "partial cause":
        part["movement"]["anchor"] = "donations"
    elif fault == "wrong component":
        part["movement"]["source_subject"] = "grants"
    elif fault == "table":
        pg.tables.clear()
    elif fault == "table label":
        pg.tables[0].rows[1].cells[0] = "Other grants"
    elif fault == "snapshot":
        pg.raw_tables.clear()
    elif fault == "body":
        pg.text = pg.text.replace("8000", "8100")
    elif fault in {"wrong column", "witness", "basis", "duplicate row", "source sign"}:
        row = next(r for r in e.observations.values() if r.id.startswith("whole-"))
        edit = {"wrong column": dict(column_id=2), "witness": dict(evidence=[]),
                "source sign": dict(raw_value="(8000)"), "basis": dict(period_type="fiscal_year"),
                "duplicate row": dict(id="another")}[fault]
        changed = row.model_copy(update=edit)
        e.observations[changed.id] = changed
    with pytest.raises(ValueError):
        check(case, ordered(case[3]))
