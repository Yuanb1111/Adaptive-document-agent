"""An explicitly quoted subject belongs to its own dated movement."""
from dataclasses import replace

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_changes import validate_published_change
from adaptive_document_agent.agent.exhibit_plan import Authorship
from adaptive_document_agent.models import DocumentPage
from tests.test_exhibit_graph import branch
from tests.test_exhibit_graph_context import verify
from tests.test_exhibit_plan import scoped, submit
from tests.test_exhibit_recovery_evidence import recovery


SUBJECT = "Our project grants"
DATE = "for the year ended June 30, 2020"
EVENT = f"{SUBJECT} increased {DATE}"
LINK = "mainly due to"
REASON = "more local donations from new members"


def single(*, event=EVENT, subject=SUBJECT, prefix="", link=LINK, reason=REASON, ending="."):
    _, catalog, evidence, plan, copy = recovery()
    text = f"{prefix}{event}, {link} {reason}{ending}"
    source = ExhibitPassages([dict(page=1, text=text)])
    evidence.pages[0] = DocumentPage(page_number=1, text=text)
    driver, = plan["drivers"]
    driver["scope"] = "FY2020"
    driver["movement"].update(evidence=text, source_subject=subject, anchor="local donations",
                              graph=dict(event=event, selected=1, branches=[
                                  branch(1, 0, "contributes", link, reason)]))
    return scoped((source, catalog, evidence, plan, copy))


@pytest.mark.parametrize("name", [SUBJECT, "The project grants", "Our\nproject grants"])
def test_complete_source_noun_phrase_survives_writing_reload_and_publication(name):
    case = single(event=EVENT.replace(SUBJECT, name), subject=" ".join(name.lower().split()),
                  prefix="Our project grants had been stable. ")
    verified = verify(case)
    assert verified.causal.subject.text == name
    assert verified.causal.event.start == verified.causal.subject.start
    assert verified.causal.explicit_subject == " ".join(name.lower().split())
    assert verified.period.endpoint.source_name == verified.causal.subject
    assert verified.period.endpoint.source_amount is None
    assert verified.period.endpoint.raw == "3000" and not verified.levels
    page, facts = submit(case, native=True)
    saved = Authorship.model_validate_json(page.authorship.model_dump_json())
    assert saved.project() == page.declaration
    driver, = facts.drivers
    owner = driver._source_fact
    assert owner.change.subject == "Project grants"
    assert owner.change.period == verified.period
    assert owner.change.attribution.source_subject == verified.causal.explicit_subject
    validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)
    driver._source_fact = replace(owner, change=replace(owner.change, source_direction=verified.causal.subject))
    with pytest.raises(ValueError):
        validate_published_change(driver, facts.coordinates, case[2].observations, case[2].pages)


def test_list_keeps_each_reason_at_its_own_literal_marker():
    case = single(link="mainly due to (i)", ending="; and (ii) new local sponsorships.")
    movement = case[3]["drivers"][0]["movement"]
    movement["graph"]["branches"].append(branch(2, 0, "contributes", "and (ii)", "new local sponsorships"))
    assert len(verify(case).causal.graph.branches) == 2
    movement["graph"]["branches"].pop()
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("name", [
    "Its project grants", "Their project grants", "Our adjusted project grants",
    "Our project grant", "Our total project grants", "Our-project grants", "Our the project grants",
    "Our project grants and donations", "Our project grants elsewhere",
])
def test_short_label_cannot_admit_another_owner_alias_or_qualifier(name):
    with pytest.raises(ValueError):
        verify(single(subject=name, event=EVENT.replace(SUBJECT, name)))


@pytest.mark.parametrize("prefix", ["Their", "Its", "Your"])
def test_omitting_the_possessor_from_the_declaration_cannot_hide_another_owner(prefix):
    with pytest.raises(ValueError):
        verify(single(subject="Project grants", event=EVENT.replace("Our", prefix)))


@pytest.mark.parametrize("prefix", [
    "Forecasts show that ", "If approved, ", "On a revised basis, ", "Excluding grants, ",
])
def test_clipped_qualifications_are_not_removed_by_the_determiner_check(prefix):
    with pytest.raises(ValueError):
        verify(single(prefix=prefix))


@pytest.mark.parametrize("edit", [
    "may have increased", "rose and increased", "decreased", "increased by 10%",
    "increased in 2019 and", "increased and operating costs rose", "increased to USD 4.0 million",
])
def test_dated_effect_cannot_change_direction_or_add_unverified_material(edit):
    with pytest.raises(ValueError):
        verify(single(event=EVENT.replace("increased", edit)))


@pytest.mark.parametrize("field,value", [
    ("raw_value", "3333"), ("value", 3456000), ("period", "FY2019"), ("period_end", "2020-12-31"),
    ("unit_scale", 1), ("column_id", 1), ("row_id", 3), ("table_id", None), ("evidence", []),
    ("currency", "EUR"), ("unit", "multiple"), ("raw_unit", "USD billion"),
    ("entity", "Regional trust"), ("category_dimensions", {"region": "Northern"}),
    ("metric_original", "Other grants"), ("validation_status", "invalid"), ("anomaly_notes", ["ambiguous"]),
])
def test_single_period_does_not_bypass_a_conflicting_observation(field, value):
    case = single()
    rows = case[2].observations
    key, = verify(case).rows
    rows[key] = rows[key].model_copy(update={field: value})
    with pytest.raises(ValueError):
        verify(case)


@pytest.mark.parametrize("change", ["raw", "table", "page", "header"])
def test_the_reported_cell_still_needs_the_original_physical_row(change):
    case = single()
    page = case[2].pages[1]
    if change == "raw":
        page.raw_tables[0].raw_cells[0][3] = "9000"
    elif change == "table":
        page.tables[0].rows[0].cells[3] = "3500"
    elif change == "header":
        page.tables[0].headers[3] = "FY2019"
    else:
        page.text = page.text.replace("3000", "7890")
    with pytest.raises(ValueError):
        verify(case)


def test_recovery_subject_cannot_be_borrowed_from_the_prior_movement():
    case = recovery(prefix="Our total project grants fell last year. However, ")
    movement = case[3]["drivers"][0]["movement"]
    assert verify(case).causal.subject.text == SUBJECT
    movement["source_subject"] = "Our total project grants"
    with pytest.raises(ValueError, match="recovery event"):
        verify(case)


def test_a_continuing_offset_cannot_be_clipped_by_the_quotation():
    case = single(ending=". This was partially offset by higher fees.")
    movement = case[3]["drivers"][0]["movement"]
    movement["evidence"] = movement["evidence"].split(" This")[0]
    with pytest.raises(ValueError, match="offset"):
        verify(case)
