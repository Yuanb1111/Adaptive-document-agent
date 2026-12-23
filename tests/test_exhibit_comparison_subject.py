"""The noun in reader copy, quoted phrase and chart row have different evidence roles."""
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship, wording_schema
from adaptive_document_agent.models import TableRow
from tests.test_exhibit_graph import branch
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import scoped, submit
from tests.test_exhibit_series_basis import basis


NOUN = "community project grants"
NAME = "Our " + NOUN
EVENT = (NAME + " increased by 100.0% from USD 1.0 million for the year ended June 30, 2018 "
         "to USD 2.0 million for the year ended June 30, 2019, and further increased by "
         "50.0% to USD 3.0 million for the year ended June 30, 2020,")
LINK = "mainly due to"
WHY = "local donations"
MORE = "matching funds from volunteers"


def comparison(event=EVENT, *, noun=NOUN, explicit=NAME, prefix="", ending=".", named=False,
               link=LINK, join=" and ", wrapped=False):
    text = f"{prefix}{event} {link} {WHY}{join}{MORE}{ending}"
    case = basis(text, wrapped=wrapped)
    _, _, evidence, plan, copy = case
    graph = dict(event=event, selected=1, branches=[
        branch(1, 0, "contributes", link, WHY), branch(2, 0, "contributes", link, MORE)])
    plan["drivers"] = [dict(subject=noun, scope="FY2018 to FY2020", relation="reported_cause",
        passages=["p1.1"], movement=dict(source_subject=explicit, display_subject="Project grants",
            passage="p1.1", direction="increase", anchor=WHY, graph=graph, evidence=text, window=None))]
    copy["driver_1"] = dict(form="statement", link="due to", emphasis="mainly",
                            phrases=[dict(node=1, phrase=WHY), dict(node=2, phrase=MORE)])
    if named:
        page = evidence.pages[1]
        table = page.tables[0]
        cells = [noun, *table.rows[0].cells[1:]]
        table.raw_cells.append(cells.copy())
        table.raw_body_lines.append(" ".join(cells))
        table.rows.append(TableRow(cells=cells, page=2))
        page.raw_tables = [table.model_copy(deep=True)]
        page.text += "\n" + table.raw_body_lines[-1]
        for row in list(evidence.observations.values())[:3]:
            witness = row.evidence[0].model_copy(update=dict(row_label=noun))
            extra = row.model_copy(update=dict(id="other-" + row.id, metric_original=noun,
                                               row_id=1, evidence=[witness]))
            evidence.observations[extra.id] = extra
        evidence.result.observations = list(evidence.observations.values())
    return scoped(case)


@pytest.mark.parametrize("native,named", [(True, False), (False, True), (True, True), (False, False)])
@pytest.mark.parametrize("prefix,article", [("", "Our"), ("However, ", "the")])
def test_separate_names_preserve_every_physical_witness(native, named, prefix, article):
    full = article + " " + NOUN
    case = comparison(EVENT.replace(NAME, full), prefix=prefix, explicit=full, named=named, wrapped=True)
    resolved = verify(case)
    assert resolved.causal.subject.text == full
    assert resolved.causal.reader_noun.text == NOUN
    assert [level.source_name.text for level in resolved.levels] == [full] * 3
    page, facts = submit(case, native=native)
    assert page.authorship.plan.model_dump() == case[3]
    saved = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert saved.project() == page.declaration
    item, = facts.drivers
    fact = item._source_fact
    assert fact.subject == NOUN and NOUN in item.description
    assert fact.change.attribution.display_subject == "Project grants"
    proof = fact.change.attribution.comparison_subject
    assert proof.page == 2 and proof.display_row == 0
    assert proof.named_row == (1 if named else None)
    assert [x.raw for x in proof.cells] == ["1000", "2000", "3000"]
    assert [x.raw for x in proof.named_cells] == ([x.raw for x in proof.cells] if named else [])
    assert not {x.observation for x in proof.cells} & {x.observation for x in proof.named_cells}
    assert proof.noun.text == case[0].pages[1][proof.noun.start:proof.noun.end]
    validate_published_change(item, facts.coordinates, case[2].observations, case[2].pages)
    stale = replace(fact.change.attribution, comparison_subject=replace(proof, display_row=1))
    item._source_fact = replace(fact, change=replace(fact.change, attribution=stale))
    with pytest.raises(ValueError):
        validate_published_change(item, facts.coordinates, case[2].observations, case[2].pages)


@pytest.mark.parametrize("noun", ["community", "grants", "foreign project grants", "the " + NOUN,
                                   NOUN + " only", "community grants", "their " + NOUN])
def test_incomplete_or_fabricated_reader_name_is_rejected(noun):
    with pytest.raises(ValueError):
        verify(comparison(noun=noun))


@pytest.mark.parametrize("owner", ["Its", "Their", "Your", "His", "Our adjusted", "Our the"])
def test_a_possessor_or_other_modifier_cannot_be_dropped(owner):
    full = owner + " " + NOUN
    with pytest.raises(ValueError):
        verify(comparison(EVENT.replace(NAME, full), explicit=full))


@pytest.mark.parametrize("wrong", [NOUN, "its " + NOUN, "our project grants", "project grants only"])
def test_source_locator_stays_complete(wrong):
    with pytest.raises(ValueError):
        verify(comparison(explicit=wrong))


@pytest.mark.parametrize("named", [False, True])
def test_a_direct_comparison_can_give_amounts_without_rates(named):
    event = EVENT.replace(" by 100.0%", "").replace(" by 50.0%", "")
    result = verify(comparison(event, join=", as well as ", named=named))
    assert result.comparison_subject.noun.text == NOUN
    assert len(result.levels) == 3 and len(result.causal.graph.branches) == 2


@pytest.mark.parametrize("noun", ["community awards", "community project grants receivable"])
def test_matching_quoted_and_reader_names_still_need_the_displayed_measure(noun):
    full = "Our " + noun
    with pytest.raises(ValueError):
        verify(comparison(EVENT.replace(NAME, full), noun=noun, explicit=full, named=True))


def test_separately_displayed_matching_row_is_ambiguous():
    case = comparison(named=True)
    endpoints = case[2].endpoints["a"]
    for label, groups in list(endpoints.items()):
        endpoints[label] = list(groups) + [tuple("other-" + oid for oid in pair) for pair in groups]
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("kwargs", [
    dict(prefix="Provided the plan is approved, "), dict(prefix="Adjusted for new members, "),
    dict(ending=", excluding overseas receipts."), dict(ending=". This was partially offset by fees."),
    dict(join=" but without "), dict(join=", counterbalanced by "), dict(link="was unrelated to"),
    dict(ending=""), dict(prefix="The board predicted that "),
])
def test_complete_statement_and_all_qualifiers_are_required(kwargs):
    with pytest.raises(ValueError):
        verify(comparison(**kwargs))


@pytest.mark.parametrize("before,after", [
    ("100.0%", "99.9%"), ("50.0%", "49.0%"), ("100.0%", "50.0%"),
    ("increased by", "might increase by"), ("and further", "while costs"),
    ("50.0%", "51.0% excluding new contracts"), ("USD 2.0", "USD 2.1"),
    ("USD 3.0", "EUR 3.0"), ("June 30, 2019", "June 29, 2019"),
    ("year ended June 30, 2018", "six months ended June 30, 2018"),
    ("2.0 million for", "2.0 million in fees for"), ("further increased", "further decreased"),
    ("grants increased", "grants and sales increased"), ("2019,", "2019, before adjustment,"),
    ("2018 to", "2018, whereas other grants rose to"), ("2020,", "2020, including loans,"),
])
def test_each_dated_predicate_percentage_and_level_is_checked(before, after):
    with pytest.raises(ValueError):
        verify(comparison(EVENT.replace(before, after)))


@pytest.mark.parametrize("stage", ["omit", "role", "reason", "scope", "window", "display", "page"])
def test_named_comparison_cannot_borrow_a_cause_or_date(stage):
    case = comparison()
    d, = case[3]["drivers"]
    m = d["movement"]
    branches = m["graph"]["branches"]
    if stage == "omit":
        branches.pop()
    elif stage == "role":
        branches[-1]["role"] = "offsets"
    elif stage == "reason":
        branches[-1]["reason"] = "matching funds"
    elif stage == "scope":
        d["scope"] = "FY2019 to FY2020"
    elif stage == "window":
        m["window"] = EVENT
    elif stage == "display":
        m["display_subject"] = "Membership fees"
    else:
        m["passage"] = "p2.1"
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("field,value", [
    ("normalized_value", 7), ("raw_value", "12"), ("value", 0), ("unit_scale", 1),
    ("currency", "EUR"), ("raw_unit", "GBP thousand"), ("column_id", 1),
    ("entity", "Another division"), ("period_end", "2019-01-01"),
    ("validation_status", "invalid"), ("table_id", "wrong"), ("evidence", []),
])
@pytest.mark.parametrize("named", [False, True])
def test_each_intermediate_witness_is_revalidated(field, value, named):
    case = comparison(named=named)
    rows = case[2].observations
    key = ("other-" if named else "") + list(rows)[1]
    rows[key] = rows[key].model_copy(update={field: value})
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("fault", ["missing", "duplicate", "source", "table", "snapshot", "different"])
def test_parallel_row_must_have_all_the_same_signed_cells(fault):
    case = comparison(named=True)
    obs, page = case[2].observations, case[2].pages[1]
    table = page.tables[0]
    key = "other-" + list(obs)[1]
    if fault == "missing":
        obs.pop(key)
    elif fault == "duplicate":
        obs["copy"] = obs[key].model_copy(update=dict(id="copy"))
    elif fault == "source":
        page.text = page.text.replace(NOUN, "Unrelated receipts")
    elif fault == "table":
        table.column_types[1] = "percentage"
    elif fault == "snapshot":
        page.raw_tables.clear()
    else:
        # Both still round to the amount quoted in the text.
        witness = obs[key].evidence[0].model_copy(update=dict(text="2001"))
        obs[key] = obs[key].model_copy(update=dict(raw_value="2001", value=2001000,
                                                  normalized_value=2001000, evidence=[witness]))
        table.rows[1].cells[2] = table.raw_cells[1][2] = "2001"
        old = table.raw_body_lines[1]
        table.raw_body_lines[1] = old.replace("2000", "2001")
        page.text = page.text.replace(old, table.raw_body_lines[1])
        page.raw_tables = [table.model_copy(deep=True)]
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("form", ["reference", "plural_reference", "synonym"])
def test_implicit_wording_cannot_hide_the_source_measure(form):
    case = comparison(named=True)
    page, _ = submit(case, native=True)
    schema = wording_schema({"a": page.authorship.plan})
    copy = case[4]
    copy["driver_1"].update(form=form, link="to")
    with pytest.raises(ValueError):
        schema.model_validate(dict(a=copy))
