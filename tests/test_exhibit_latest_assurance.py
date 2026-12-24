"""Relative assurance needs an authored subject, an original marker and its unique dated cell."""
from copy import deepcopy
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.exhibit_restatements import bind_display_copy
from adaptive_document_agent.services.claim_facts import (
    BoundNarrative, Fact, Mention, Reference, Role, TableCell, TableComponent,
)
from tests.test_exhibit_restatements import row


QUESTION = "Can facilities support future demand?"
ANCHOR = "The latest facility-provision balance"
WORDING = ANCHOR + " is unaudited, so its audited amount remains unknown."
SUBJECT = "Unaudited September 2023 balance"
SERIES = [row(metric="Facility provisions", period="2023-02-28", raw="42", assurance="unknown"),
          row(metric="Facility provisions")]
TITLE = "The figures for 2023-09-30 are unaudited."


def reference(text, page=7, start=20):
    return Reference(page, start, start + len(text), text)


def context(text=WORDING, mention=ANCHOR, *, subject=SUBJECT, marker="EUR\n   (unaudited)",
            page=7, component=None):
    decision = Fact(Role.DECISION, 0, len(QUESTION), QUESTION, (reference("facilities"),),
        subject="facilities", relation="decision_criterion",
        mention=Mention(4, 14, "facilities", "name", "same"))
    limit = Fact(Role.LIMITATION, 0, len(text), text, (reference(marker, page),), subject=subject,
        relation="scope_limit" if component else "source_condition", table_component=component,
        mention=Mention(0, len(mention), mention, "paraphrase" if mention.startswith("The ") else "name", "different"))
    return BoundNarrative.compose(decision, limit, (), ())


def verify(rows=SERIES, *, comparison="", **kw):
    ctx = context(**kw)
    fields = dict(judgment=QUESTION, qualification=ctx.statements[1].text)
    return bind_display_copy(fields, rows, comparison, narrative=ctx)


@pytest.mark.parametrize("metric,name", [
    ("Facility provisions", "facility-provision"), ("Total facility provisions", "facility provision"),
    ("Service obligations", "service obligation"), ("Facility liabilities", "facility-liability"),
    ("Deposits", "deposits"),
])
def test_attested_subject_keeps_original_prose_and_precise_dated_caption(metric, name):
    rows = [dict(x, metric=metric) for x in reversed(SERIES)]
    original = deepcopy(rows)
    label = f"The latest {name} observation"
    text = label + " is unaudited, and deployment is uncertain."
    result = verify(rows, text=text, mention=label)
    assert result.message(text) == text + " " + TITLE
    assert rows == original
    record, = result.evidence
    assert record["kind"] == "latest_assurance" and record["period"] == "2023-09-30"
    assert record["pages"] == [7] and record["marker"]["page"] == 7
    assert record["literal"] == text[record["start"]:record["end"]]
    assert record["raw"] == "(52)" and record["metric"] == metric


@pytest.mark.parametrize("changes", [
    dict(assurance="unknown"), dict(assurance="audited"), dict(raw=""), dict(metric="Provisions"),
    dict(pages=[]), dict(pages=[7,8]), dict(pages=[1]), dict(categories={"region":"West"}),
    dict(period="FY2023"), dict(period="2023-09-31"), dict(period="2024-01-01"),
])
def test_changed_or_missing_display_row_is_not_a_witness(changes):
    rows = [SERIES[0], dict(SERIES[1], **changes)]
    assert verify(rows).problems


@pytest.mark.parametrize("bad", [
    dict(page=8), dict(marker="(audited)"), dict(marker="not audited"), dict(marker="(unaudited)\n(audited)"),
    dict(marker="(unaudited)\n(unaudited)"), dict(marker="(unaudited) requested"),
    dict(subject="Unaudited October 2023 report"), dict(subject="Unaudited September 2022 report"),
    dict(subject="Audited September 2023 figure"), dict(subject="Not unaudited September 2023"),
    dict(subject="Unaudited September 2023 and 2024"), dict(comparison="Other reporting windows apply."),
    dict(text=ANCHOR+" is audited."), dict(text=ANCHOR+" is unaudited only in some branches."),
    dict(text=ANCHOR+" is unaudited, and costs grew 57%."),
    dict(text=ANCHOR+" is unaudited, but turnover is audited."),
    dict(text=ANCHOR+" is unaudited?"), dict(text=ANCHOR+" was not unaudited."),
])
def test_no_unsupported_predicate_residual_or_subject_changes(bad):
    assert verify(**bad).problems


def test_confirmation_must_belong_to_this_field_and_verified_narrative():
    fields = dict(judgment=QUESTION, qualification=WORDING)
    assert bind_display_copy(fields, SERIES).problems
    for key in ("judgment", "qualification"):
        changed = dict(fields)
        changed[key] += " Extra words."
        assert bind_display_copy(changed, SERIES, narrative=context()).problems
    assert verify(SERIES+[SERIES[-1]]).problems


def test_same_name_from_another_table_may_not_lend_its_assurance():
    anchor = "Facility provisions"
    text = anchor + " depend on utilization; the latest observation is unaudited."
    peer = dict(SERIES[0], metric="Total", dimensions={"section":"Facilities"}, pages=[11])
    check = lambda other: verify([*SERIES, other], text=text, mention=anchor)
    assert check(peer).message(text) == text + " " + TITLE
    for change in (dict(period="2023-10-31"),dict(raw="43"),dict(assurance="audited"),
                   dict(entity="Other"),dict(currency="USD"),dict(unit="ratio"),dict(scale=1)):
        assert check(dict(peer, **change)).problems
    assert verify([*SERIES, peer]).problems  # A paraphrase cannot choose a series.


def test_explicit_category_needs_its_own_exact_component_cell():
    name = "Building repairs"
    text = name + " form one part of maintenance costs, and its latest balance is unaudited."
    rows = [dict(x,metric="Maintenance costs",categories={"category":name}) for x in SERIES]
    cell = TableCell("cell",3,"2023-09-30","(52)","(79)",-52000,"currency",1000,"EUR")
    proof = TableComponent("table",name,"Total maintenance costs",1,2,3,reference("Budget"),
                           reference(name),reference("Total maintenance costs"),(cell,))
    def check(component):
        return verify(rows, text=text, mention=name,
                      subject="Unaudited repairs within maintenance costs", component=component)
    assert check(proof).message(text) == text + " " + TITLE
    for invalid in (None, replace(proof,item_name="Inspection"),replace(proof,item=reference(name,9)),
                    replace(proof,cells=(cell,cell)),replace(proof,cells=(replace(cell,raw="52"),))):
        assert check(invalid).problems
