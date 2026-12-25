"""A follow-up reason must still name or unambiguously resume the measured change."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship
from tests.test_change_series import FLOW, LIST
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_graph import branch, graph
from tests.test_exhibit_level_evidence import REVERSED
from tests.test_exhibit_plan import scoped, submit


CHANGE = FLOW.split(", mainly due to")[0] + "."
LEVELS = LIST.split(" The increases")[0]
RESUMED = "This increase was primarily due to"
NAMED = "The increases in project grants are primarily attributable to"
OFFSET = "This was partially offset by"


def continuation(event=CHANGE, link=RESUMED, offset=None, *, between="", before_offset="", reason="local donations",
                 basis=None):
    text = f"{event} {between}{link} {reason}."
    branches = [branch(1, 0, "contributes", link, reason)]
    if offset:
        text += f" {before_offset}{offset} fewer renewals."
        branches.append(branch(2, 0, "offsets", offset, "fewer renewals"))
    listed = event.startswith("Our project grants")
    case = whole(text, basis or ("date" if listed else "FY"))
    movement = case[3]["drivers"][0]["movement"]
    if listed:
        movement["source_subject"] = "Our project grants"
    movement.update(anchor=reason, graph=dict(event=event, selected=1, branches=branches))
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy.update(emphasis="primarily", phrases=[dict(node=b["node"], phrase=b["reason"]) for b in branches])
    return scoped(case)


def test_predicate_only_offset_keeps_the_exact_link_and_full_context():
    case = continuation(offset=OFFSET)
    graph(case)['branches'][0]['link'] = 'primarily due to'
    graph(case)['branches'][1]['link'] = 'partially offset by'
    edge = resolved(case).causal.graph.branches[1]
    assert edge.role == 'offsets' and edge.link.text == 'partially offset by'
    assert case[0].pages[1][edge.link.start:edge.link.end] == edge.link.text
    assert case[0].pages[1][:edge.link.start].endswith('This was ')


@pytest.mark.parametrize('opening', ['This was not ', 'The loss was ', 'This might be ',
                                     'Other receipts also fell. This was ', 'This was also '])
def test_predicate_only_offset_cannot_omit_a_qualifier_or_new_event(opening):
    case = continuation(offset=opening+'partially offset by')
    graph(case)['branches'][1]['link'] = 'partially offset by'
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("event,link,offset", [
    (CHANGE, RESUMED, None), (CHANGE, RESUMED, OFFSET), (LEVELS, NAMED, None),
    (LEVELS, NAMED.replace("increases in", "increases\nin"), None),
], ids=["resumed", "offset", "named-list", "reflowed-list"])
def test_follow_up_preserves_declared_roles_and_every_printed_level_through_publication(event, link, offset):
    case = continuation(event, link, offset)
    plan, wording = deepcopy(case[3:])
    checked = resolved(case)
    page, facts = submit(case, native=True)
    saved = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert saved.plan.model_dump() == plan and saved.wording == wording
    assert saved.project() == page.declaration
    driver, = facts.drivers
    owner = driver._source_fact
    edge = owner.change
    proof = edge.attribution
    assert json.loads(proof.declared_graph) == graph(case)
    assert json.loads(proof.graph_copy) == wording["driver_1"]
    assert proof.graph == checked.causal.graph and proof.graph.origin == "declared"
    assert edge.source_comparison.text == event
    assert proof.connector.text == link
    assert edge.source_direction.text == ("increases" if event == LEVELS else "increased")
    assert (edge.start, *edge.intermediate, edge.end) == checked.levels
    assert [level.raw for level in checked.levels] == ["1000", "2000", "3000"]
    text = case[0].pages[1]
    assert proof.excerpt.text == text
    for ref in (edge.source_comparison, edge.source_direction, edge.source_cause, proof.anchor):
        assert ref.page == 1 and ref.text == text[ref.start:ref.end]
    for item, declared in zip(proof.graph.branches, graph(case)["branches"], strict=True):
        assert (item.role, item.link.text, item.reason.text) == (
            declared["role"], declared["link"], declared["reason"])
        for ref in (item.reason, item.link):
            assert ref.page == 1 and ref.text == text[ref.start:ref.end]
    if offset:
        assert driver.description.endswith("local donations, partly offset by fewer renewals.")
    pages = [NS(page_number=1, text=text)]
    validate_published_change(driver, facts.coordinates, case[2].observations, pages)
    driver._source_fact = replace(owner, change=replace(edge, source_comparison=proof.excerpt))
    with pytest.raises(ValueError, match="Stale"):
        validate_published_change(driver, facts.coordinates, case[2].observations, pages)


def test_separate_reference_and_link_still_retain_the_authored_split():
    case = continuation()
    graph(case)["branches"][0]["link"] = "primarily due to"
    checked = resolved(case)
    assert checked.causal.event.text == CHANGE
    assert checked.causal.link.text == "primarily due to"


def test_decrease_resumes_the_interim_comparison_without_borrowing_the_annual_increase():
    event = FLOW.split("local donations. ")[1].split(" due to")[0] + "."
    case = continuation(event, RESUMED.replace("increase", "decrease"), reason="delayed approvals")
    driver, = case[3]["drivers"]
    driver["scope"] = "6M2019 to 6M2020"
    driver["movement"]["direction"] = "decrease"
    _, facts = submit(scoped(case), native=True)
    edge = facts.explanations[0].change
    assert (edge.start.period, edge.end.period, edge.direction) == ("6M2019", "6M2020", "decrease")
    assert edge.source_direction.text == "decreased"


@pytest.mark.parametrize("event,link", [
    (CHANGE, "This decrease was primarily due to"),
    (CHANGE, "This increase in fees was primarily due to"),
    (CHANGE, "This increase was not primarily due to"),
    (CHANGE.replace("and further increased", "while operating costs increased"), RESUMED),
    (CHANGE.replace("increased from", "were expected to increase from"), RESUMED),
    (LEVELS, RESUMED),
    (LEVELS, NAMED.replace("project grants", "fees")),
    (LEVELS, NAMED.replace("project grants", "project grants and fees")),
    (LEVELS, NAMED.replace("increases", "decreases")),
    (LEVELS, NAMED.replace("are", "are not")),
    (LEVELS.replace("2.0", "2.1"), NAMED),
    (LEVELS.replace(", respectively", ""), NAMED),
])
def test_literal_link_cannot_supply_an_unrelated_or_contradicted_change(event, link):
    with pytest.raises(ValueError):
        resolved(continuation(event, link))


@pytest.mark.parametrize("changes", [
    dict(between="\n\n"),
    dict(offset=OFFSET, before_offset="\n\n"),
    dict(between="Operating costs rose. "),
    dict(offset=OFFSET, before_offset="Operating costs rose. "),
    dict(offset="This decrease was partially offset by"),
    dict(offset="This was not partially offset by"),
    dict(offset="The increase in fees was partially offset by"),
])
def test_counterweight_and_cause_cannot_cross_independent_context(changes):
    with pytest.raises(ValueError):
        resolved(continuation(**changes))


@pytest.mark.parametrize("truncated", [True, False])
def test_compound_statement_cannot_hide_a_second_measure(truncated):
    case = continuation(event=CHANGE[:-1] + ", while operating costs increased.")
    if truncated:
        graph(case)["event"] = CHANGE[:-1]
    with pytest.raises(ValueError):
        resolved(case)


def test_a_date_only_comparison_cannot_borrow_the_second_date_from_another_clause():
    event = "Project grants increased from FY2018 to FY2020."
    checked = resolved(continuation(event))
    assert [level.period for level in checked.levels] == ["FY2018", "FY2020"]
    with pytest.raises(ValueError):
        resolved(continuation(event.replace(" to ", " onward, while fee eligibility was extended to ")))


def test_latest_first_totals_have_their_own_signed_delta():
    event = REVERSED.split(" This increase")[0]
    bound = resolved(continuation(event, basis="date"))
    assert bound.delta.text == "USD 2.0 million"
    assert [level.source_amount.text for level in bound.levels] == ["USD 1.0 million", "USD 3.0 million"]


@pytest.mark.parametrize("old,new", [
    ("which represented an increase", "while operating costs posted an increase"),
    ("which represented an increase", "which represented an expected increase"),
    ("USD 2.0", "USD 2.5"), ("USD 2.0", "GBP 2.0"),
    ("USD 1.0", "USD 1.7"), ("June 30, 2020", "June 29, 2020"),
])
def test_latest_first_totals_cannot_lend_their_dates_to_another_change(old, new):
    event = REVERSED.split(" This increase")[0]
    with pytest.raises(ValueError):
        resolved(continuation(event.replace(old, new), basis="date"))


@pytest.mark.parametrize("subject", ["This", "The increase in project grants"])
def test_shortening_the_excerpt_cannot_drop_a_stated_counterweight(subject):
    case = continuation(offset=f"{subject} was partially offset by")
    movement = case[3]["drivers"][0]["movement"]
    movement["evidence"] = movement["evidence"].split("local donations.")[0] + "local donations."
    graph(case)["branches"].pop()
    with pytest.raises(ValueError):
        resolved(case)


def test_independent_offset_on_another_measure_does_not_attach_to_this_event():
    case = continuation(offset="The increase in fees was partially offset by")
    graph(case)["branches"].pop()
    case[4]["driver_1"]["phrases"].pop()
    checked = resolved(case)
    assert checked.causal.reason.text == "local donations"


@pytest.mark.parametrize("edit", ["missing", "reversed", "nested"])
def test_follow_up_offset_keeps_its_own_sign_and_parent(edit):
    case = continuation(offset=OFFSET)
    branches = graph(case)["branches"]
    if edit == "missing":
        branches.pop()
    elif edit == "reversed":
        branches[-1]["role"] = "contributes"
    else:
        branches[-1]["parent"] = 1
    with pytest.raises(ValueError):
        resolved(case)
