"""A period handle identifies rows, never a quotation supplying missing dates."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship
from tests.test_exhibit_causality import resolved, whole
from tests.test_exhibit_cross_sentence import CHANGE, OFFSET, RESUMED, continuation
from tests.test_exhibit_graph import branch, graph, graph_case
from tests.test_exhibit_graph_components import EFFECT, component
from tests.test_exhibit_plan import scoped, submit


def echo(case):
    driver, = case[3]["drivers"]
    driver["movement"]["window"] = driver["scope"]["option"]
    return case


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("build", [lambda: scoped(graph_case()), continuation])
def test_same_verified_period_reference_is_retained_but_supplies_no_source_dates(native, build):
    case = build()
    direct = resolved(case)
    echo(case)
    original = deepcopy(case[3])
    page, facts = submit(case, native=native)
    assert resolved(case) == direct and direct.window is None
    stored = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert stored.plan.model_dump() == case[3] == original
    assert stored.project() == page.declaration
    assert facts.explanations[0].change.attribution.window is None
    pages = [SimpleNamespace(page_number=1, text=case[0].pages[1])]
    validate_published_change(facts.drivers[0], facts.coordinates, case[2].observations, pages)


@pytest.mark.parametrize("change", ["foreign", "caption", "invented", "different_rows", "direction", "excerpt",
                                    "component", "legacy", "missing_dates"])
def test_period_id_cannot_supply_an_earlier_comparison_or_override_the_evidence(change):
    case = echo(scoped(component()) if change == "component" else continuation())
    driver, = case[3]["drivers"]
    movement = driver["movement"]
    if change == "foreign":
        movement["window"] = movement["window"] + "0"
    elif change == "caption":
        movement["window"] = "FY2018 to FY2020"
    elif change == "invented":
        driver["scope"]["option"] = movement["window"] = "made-up"
    elif change == "different_rows":
        driver["scope"]["option"] = movement["window"] = scoped(component())[3]["drivers"][0]["scope"]["option"]
    elif change == "direction":
        movement["direction"] = "decrease"
    elif change == "excerpt":
        movement["evidence"] = movement["evidence"].replace("local", "foreign")
    elif change == "component":
        graph(case)["event"] = EFFECT
    elif change == "legacy":
        driver["scope"] = "FY2018 to FY2020"
    else:
        graph(case)["event"] = CHANGE.split(" from ")[0]
    with pytest.raises(ValueError):
        resolved(case)


def nested(*, component_link="arising from", offset_link="primarily due to", gap=" "):
    gain = "an increase in renewals"
    loss = "a decrease in subscriptions"
    text = (f"{CHANGE} {RESUMED} (i) {gain}{gap}{component_link} improved service; "
            f"and (ii) new donations. {OFFSET} {loss} {offset_link} delayed permits.")
    case = scoped(whole(text))
    driver, = case[3]["drivers"]
    branches = [branch(1, 0, "contributes", RESUMED, gain, "increase", "renewals"),
                branch(2, 1, "contributes", component_link, "improved service"),
                branch(3, 0, "contributes", RESUMED, "new donations"),
                branch(4, 0, "offsets", OFFSET, loss, "decrease", "subscriptions"),
                branch(5, 4, "contributes", offset_link, "delayed permits")]
    driver["movement"].update(graph=dict(event=CHANGE, selected=2, branches=branches),
                              anchor="improved service")
    copy = case[4]["driver_1"]
    del copy["reason"]
    copy["phrases"] = [dict(node=b["node"], phrase=b["measure"] or b["reason"]) for b in branches]
    return case


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("gap", [" ", "\n"])
def test_nested_cause_in_follow_up_and_offset_keeps_its_own_signed_parent(native, gap):
    case = echo(nested(gap=gap))
    page, facts = submit(case, native=native)
    edge = facts.explanations[0].change
    path = edge.attribution.graph
    assert [x.node for x in path.path(2)] == [1, 2]
    assert [x.node for x in path.path(5)] == [4, 5]
    assert path.path(5)[0].role == "offsets"
    assert page.drivers[0].description.endswith(
        "partly offset by a decrease in subscriptions (due to delayed permits).")
    for b in path.branches:
        for ref in (b.link, b.reason):
            assert case[0].pages[ref.page][ref.start:ref.end] == ref.text
    pages = [SimpleNamespace(page_number=1, text=case[0].pages[1])]
    validate_published_change(facts.drivers[0], facts.coordinates, case[2].observations, pages)


@pytest.mark.parametrize("defect", ["skip", "wrong_parent", "offset", "swapped", "standalone", "unnamed",
                                    "detached", "qualifier", "negative", "correlation", "overlap", "partial"])
def test_child_cannot_bridge_an_omission_or_claim_an_unrelated_parent(defect):
    opts = {"detached": dict(gap="; (iii) "), "qualifier": dict(gap=" possibly "),
            "negative": dict(offset_link="not due to"), "correlation": dict(component_link="associated with")}
    case = nested(**opts.get(defect, {}))
    edges = graph(case)["branches"]
    if defect == "skip":
        edges.pop()
    elif defect == "wrong_parent":
        edges[-1]["parent"] = 1
    elif defect == "offset":
        edges[-1]["role"] = "offsets"
    elif defect == "swapped":
        edges[3]["role"] = "contributes"
    elif defect == "standalone":
        edges[1]["parent"] = 0
    elif defect == "unnamed":
        edges[0].update(measure=None, direction=None)
    elif defect == "overlap":
        edges[0]["reason"] += " arising from"
    elif defect == "partial":
        edges[-1]["reason"] = "delayed"
    with pytest.raises(ValueError):
        resolved(case)


@pytest.mark.parametrize("link", ["from", "From", "FROM"])
def test_bare_origin_cannot_be_promoted_to_an_independent_cause(link):
    with pytest.raises(ValueError, match="complete attribution words"):
        resolved(nested(component_link=link))


@pytest.mark.parametrize("native", [True, False])
def test_literal_origin_is_retained_without_turning_it_into_an_extra_cause(native):
    reason = "an increase in renewals from existing members"
    measure = "renewals from existing members"
    case = continuation(reason=reason, offset=OFFSET)
    movement = case[3]["drivers"][0]["movement"]
    movement.update(anchor=measure)
    movement["graph"]["branches"][0].update(direction="increase",measure=measure)
    case[4]["driver_1"]["phrases"][0]["phrase"] = measure
    page, facts = submit(case, native=native)
    assert reason in page.drivers[0].description
    assert "due to existing members" not in page.drivers[0].description
    assert "offset by fewer renewals" in page.drivers[0].description
    assert len(facts.explanations[0].change.attribution.graph.branches) == 2
