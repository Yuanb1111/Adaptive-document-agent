"""Multi-level movements must retain all cells and the cause of their own window."""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.change_evidence import check_separate_causes
from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.exhibit_changes import bind_change, validate_published_change
from adaptive_document_agent.agent.exhibit_facts import period_facts
from adaptive_document_agent.agent.exhibit_wording import FullWording
from adaptive_document_agent.services.claim_facts import Fact, Reference, Role
from tests.test_exhibit_declarations import example
from tests.test_subject_references import compile_case, scenario
from tests.test_topic_coverage_review import _observation


LIST = ("Our project grants amounted to USD 1.0 million, USD 2.0 million and USD 3.0 million "
        "as of June 30, 2018, 2019 and 2020, respectively. "
        "The increases in project grants were primarily attributable to local donations.")
FLOW = ("Project grants increased from USD 1.0 million for the year ended June 30, 2018 "
        "to USD 2.0 million for the year ended June 30, 2019, and further increased "
        "to USD 3.0 million for the year ended June 30, 2020, mainly due to local donations. "
        "Project grants decreased from USD 1.4 million for the six months ended December 31, 2019 "
        "to USD 1.1 million for the six months ended December 31, 2020 due to delayed approvals.")


def series(kind):
    def row(year, value, basis=kind):
        closing = f"{year}-12-31" if basis == "6M" else f"{year}-06-30"
        label = closing if basis == "date" else basis + str(year)
        r = _observation("Project grants", label, value*1000, basis=basis)
        return r.model_copy(update=dict(unit="currency", currency="USD", unit_scale=1000,
            raw_value=str(value), raw_unit="USD thousand", period_end=closing,
            period_type="balance_sheet_date" if basis == "date" else r.period_type))
    return [row(2018, 1000), row(2019, 2000), row(2020, 3000),
            row(2019, 1400, "6M"), row(2020, 1100, "6M")]


def checked(source, kind="date", interim=False, reason=None, edit=None):
    rows = series(kind)
    if edit:
        edit(rows)
    ids = [r.id for r in rows]
    endpoints = {}
    opts = driver_periods(NS(document=NS(pages=[]), observations=rows), ids[:3], ids[3:], evidence=endpoints)
    coordinates = period_facts(opts, endpoints)
    direction, why, left, right = (("decrease", "delayed approvals", 3, 4) if interim
                                  else ("increase", "local donations", 0, 2))
    body = f"attributes the {direction} to {reason or why}."
    wording = FullWording(body=body, mention="the " + direction, link=dict(
        kind="change", passage="p2.1", direction=direction, source_subject="project grants"))
    quote = Reference(2, 4, 4 + len(source), source)
    fact = Fact(Role.SOURCE, 0, len(body), body, (quote,), scope=f"{rows[left].period} to {rows[right].period}",
                subject="Project grants", relation="reported_cause", passage_ids=("p2.1",))
    index = {r.id:r for r in rows}
    bound = bind_change(fact, wording, coordinates, index)
    page = NS(page_number=2, text="    " + source)
    item = NS(_source_fact=bound, scope=bound.scope, description=body, proof_quotes=[quote])
    validate_published_change(item, coordinates, index, [page])
    for level in (bound.change.start, *bound.change.intermediate, bound.change.end):
        for ref in (level.source_name, level.source_amount, level.source_period):
            assert page.text[ref.start:ref.end] == ref.text
    return bound, item, coordinates, index, page


@pytest.mark.parametrize("source,kind", [(LIST, "date"), (FLOW, "FY")])
def test_preserve_middle_cell_and_recheck_before_publication(source, kind):
    fact, item, coordinates, index, page = checked(source, kind)
    middle, = fact.change.intermediate
    assert middle.raw == "2000" and middle.source_amount.text == "USD 2.0 million"
    assert middle.source_period.text.endswith("2019")
    assert fact.record()["change"]["intermediate"][0]["observation"] == middle.observation
    item._source_fact = replace(fact, change=replace(fact.change, intermediate=(replace(middle, raw="22"),)))
    with pytest.raises(ValueError, match="Stale"):
        validate_published_change(item, coordinates, index, [page])


def test_independent_causes_and_opposite_directions_in_one_paragraph():
    first = checked(FLOW, "FY")[0].change
    second = checked(FLOW, "FY", interim=True)[0].change
    assert first.source_cause.end < second.source_comparison.start
    assert second.start.period == "6M2019" and not second.intermediate
    assert first.direction == "increase" and second.direction == "decrease"
    for interim, reason in [(True, "local donations"), (False, "delayed approvals")]:
        with pytest.raises(ValueError):
            checked(FLOW, "FY", interim=interim, reason=reason)


def test_distinguish_opposite_causes_even_when_a_passage_shares_one_contributor():
    source = FLOW.replace("delayed approvals", "local donations and delayed approvals")
    first = checked(source, "FY")[0]
    second = checked(source, "FY", interim=True)[0]
    check_separate_causes([first, second])
    wrong = checked(source, "FY", reason="local donations and delayed approvals")[0]
    with pytest.raises(ValueError, match="different reporting interval"):
        check_separate_causes([wrong, second])


def test_preserve_continuing_offsets_for_distinct_evidence():
    source = FLOW.split(". Project grants")[0] + ". This was partially offset by fewer renewals."
    other = "Project grants" + FLOW.split(". Project grants")[1].replace(
        "delayed approvals", "local donations and fewer renewals")
    first = checked(source, "FY", reason="local donations and fewer renewals")[0]
    second = checked(other, "FY", interim=True, reason="local donations and fewer renewals")[0]
    separate = replace(second, evidence=(replace(second.evidence[0], page=3),))
    check_separate_causes([first, separate])


@pytest.mark.parametrize("old,new", [
    ("2019", "2021"), ("June 30", "June 29"), ("2019 and", "2018 and"),
    ("2.0", "2.2"), ("USD 2", "EUR 2"), ("2.0 million", "2.0 billion"),
    ("USD 2.0 million and", ""), ("respectively", "approximately"),
    ("increases in", "decreases in"), ("in project grants", "in regional grants"),
    ("were primarily", "were not"), ("Our project", "Our other project"),
    ("The increases", "Other balances rose. The increases"),
])
def test_parallel_lists_reject_wrong_period_amount_order_ownership_or_direction(old, new):
    with pytest.raises(ValueError):
        checked(LIST.replace(old, new))


@pytest.mark.parametrize("old,new,interim", [
    ("six months", "five months", True), ("six months", "year", True),
    ("December 31", "December 30", True), ("1.4 million", "1.8 million", True),
    ("June 30", "July 31", False), ("further increased", "further decreased", False),
    ("further increased", "supplies increased", False), ("USD 2.0", "USD 2.7", False),
    ("2019, and further", "2020, and further", False), ("year ended", "period ended", False),
])
def test_qualifying_window_is_not_just_a_year(old, new, interim):
    with pytest.raises(ValueError):
        checked(FLOW.replace(old, new), "FY", interim)


def test_matching_outer_values_cannot_hide_reversal_or_absent_header():
    def reversal(rows):
        rows[1] = rows[1].model_copy(update=dict(value=4000000, raw_value="4000"))
    with pytest.raises(ValueError):
        checked(LIST.replace("2.0", "4.0"), edit=reversal)
    with pytest.raises(ValueError):
        checked(FLOW, "FY", edit=lambda rows: setattr(rows[1], "period_end", None))


@pytest.mark.parametrize("prefix", ["explains that", "reports", "states that", "notes that"])
def test_reported_driver_can_refer_to_a_unique_earlier_subject(prefix):
    data, pages = scenario("literal")
    q = data["qualification"]
    data["drivers"] = [dict(subject=q["subject"], passages=q["passages"], relation="reported_context",
                            scope="the reported measure", wording=dict(body=prefix+" the facility is open to visitors.",
                            mention="the facility", link="name"))]
    data["qualification"] = example()["qualification"]
    pages.append(dict(page=6, text="The outreach expansion program uses donated equipment."))
    assert compile_case(data, pages).explanations[0].subject_reference.predicate.text == "open to visitors"
    for bad in ["denies that", "reports that another group says", "never reports that"]:
        data["drivers"][0]["wording"]["body"] = bad+" the facility is open to visitors."
        with pytest.raises(ValueError):
            compile_case(data, pages)
