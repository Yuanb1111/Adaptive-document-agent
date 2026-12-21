"""Semantic subjects, visible wording and source ownership must survive publication together."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_wording import Wording
from tests.test_exhibit_declarations import example, words, compile_page, parse, OPTIONS, PAGES, ENDPOINTS


def reworded():
    data = example()
    data["judgment"].update(subject="Recruitment", wording=words(
        "Can ", "volunteer growth", " cover outreach while expanding beyond current sites?", "paraphrase"))
    data["qualification"].update(subject="Outreach capacity", wording=words(
        "", "This service", " depends on donated equipment for the outreach-expansion program.", "reference"))
    data["drivers"][0].update(subject="Donations", wording=words(
        "The report describes ", "equipment", " donations.", "aspect"))
    return data


def retained():
    facts = compile_page(reworded())
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=facts.drivers)
    selection = NS(decisions=[NS(reason=facts.decision.text, page=page, insight_id="i")])
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    return selection, record, dict(source_pages=deepcopy(PAGES))


def test_field_local_semantic_references_survive_exact_projection_and_publication():
    data = reworded()
    facts = compile_page(data)
    for field, fact, pn in zip([data["judgment"], data["qualification"], data["drivers"][0]],
                               [facts.decision, facts.limitation, facts.explanations[0]], [5,6,6], strict=True):
        w = field["wording"]
        anchor = fact.mention
        assert anchor.start == len(w["before"])
        assert fact.subject == field["subject"] and fact.subject not in fact.text
        assert fact.text[anchor.start:anchor.end] == anchor.text == w["mention"]
        assert fact.text == w["before"] + w["mention"] + w["after"]
        assert anchor.link == w["link"]
        ref, = fact.evidence
        assert ref.page == pn and ref.text == PAGES[pn - 5]["text"][ref.start:ref.end]
    assert restored_decisions(*retained())["i"] == facts.bound_decision


@pytest.mark.parametrize("label,parts", [
    ("Street", words("Does the ", "street", " serve all districts?")),
    ("STRASSE", words("Ist die ", "Straße", " sicher?")),
    ("可用工时", words("计划的", "当班时间", "是否足以完成服务？", "paraphrase")),
    ("Enrolment", words("Can ", "new students", " join the program?", "aspect")),
    ("River levels", words("Can river levels predict ", "river levels", " next week?")),
    ("Series", words("Within the trial, can ", "this group", " finish?", "reference")),
])
def test_position_comes_from_composition_even_for_repetition_casefold_and_unicode(label, parts):
    d = example()
    d["judgment"].update(subject=label, wording=parts, arguments=[])
    f = compile_page(d).decision
    assert f.mention.start == len(parts["before"])
    assert f.text[f.mention.start:f.mention.end] == parts["mention"]
    assert f.text == "".join(parts[k] for k in ("before","mention","after"))


@pytest.mark.parametrize("change", [
    lambda d: d["judgment"].pop("wording"),
    lambda d: d["drivers"][0]["wording"].pop("link"),
    lambda d: d["judgment"].update(subject="   "),
    lambda d: d["judgment"]["wording"].update(link="literal"),
    lambda d: d["qualification"]["wording"].update(mention="   "),
    lambda d: d["drivers"][0]["wording"].update(link="guess"),
    lambda d: d["judgment"]["wording"].update(start=4),
    lambda d: d["drivers"][0]["wording"].update(before="Reports mis"),
    lambda d: d["drivers"][0]["wording"].update(after="s."),
    lambda d: d["drivers"][0]["wording"].update(after=" " * 599),
    lambda d: d["drivers"][0].update(passages=["p999.1"]),
    lambda d: d["qualification"].update(passages=[]),
    lambda d: d["qualification"].update(text="A second version of the text."),
    lambda d: d["drivers"][0].update(description="A second version of the description."),
])
def test_bad_fields_cannot_attach_by_guessing_or_supply_independent_text(change):
    data = reworded()
    change(data)
    with pytest.raises(ValueError):
        compile_page(data)


@pytest.mark.parametrize("field", ["judgment", "qualification", "driver"])
@pytest.mark.parametrize("key,value", [("start", 998), ("link", "name"), ("text", "unrelated"), ("spelling", "exact")])
def test_saved_positions_and_labels_are_never_trusted(field, key, value):
    selection, record, context = retained()
    stored = record["fact_bindings"]["i"]
    fact = stored["drivers"][0]["explanation"] if field == "driver" else stored[field]
    fact["mention"][key] = value
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection, record, context)


def test_published_driver_and_its_proof_must_match_declaration():
    selection, record, context = retained()
    page = selection.decisions[0].page
    published, = page.source_context
    page.source_context = [published.model_copy(update=dict(description="A different group received equipment."))]
    with pytest.raises(ValueError, match="driver"):
        restored_decisions(selection, record, context)
    page.source_context = [published]
    record["fact_bindings"]["i"]["declaration"]["drivers"][0]["passages"] = ["p5.1"]
    with pytest.raises(ValueError, match="driver"):
        restored_decisions(selection, record, context)


def test_tampering_with_source_block_is_detected_on_driver_only_page():
    data = reworded()
    data["drivers"][0]["passages"] = ["p7.1"]
    source = ExhibitPassages([*PAGES, dict(page=7, text="A donation is conditional.")])
    source.pages[7] = "A donation is unrestricted."
    with pytest.raises(ValueError, match="coordinates"):
        compile_exhibit(parse(data), source, OPTIONS, ENDPOINTS)


def test_scoped_schema_has_one_copy_of_each_utterance():
    schema = declared_schema("f1", OPTIONS)
    data = reworded()
    assert schema.model_validate(data).model_dump() == data
    fields = schema.model_json_schema()["$defs"]
    for model in ["DecisionTest", "Qualification", "BoundDriver_f1"]:
        props = fields[model]["properties"]
        assert {"subject","wording","passages"} <= set(props)
        assert {"text","description"}.isdisjoint(props)


def test_change_mentioned_as_subject_still_visible_to_direction_validator():
    data = reworded()
    data["judgment"]["arguments"] = []
    f = compile_page(data)
    assert "volunteer growth" in f.bound_decision.direction_view(f.narrative)
    assert f.bound_decision.direction_view(f.narrative + " Rates decreased.").endswith(" Rates decreased.")


def test_compound_token_keeps_precise_position_without_masking_surrounding_terms():
    d = reworded()
    d["judgment"].update(wording=words("Can ", "peer-to-peer", " training offset rising costs?", "aspect"),
        arguments=[dict(phrase="peer-to-peer", term="peer-to-peer", role="proposed_activity", passage="p5.1")])
    f = compile_page(d)
    view = f.bound_decision.direction_view(f.narrative)
    assert "training offset rising costs?" in view
    assert f.narrative.startswith("Can peer-to-peer training")


def test_expanded_definition_transfers_only_unchanged_anchors():
    w = Wording(**words("The method uses the formula on ", "working time", "."))
    rendered = "The method uses the original day count on working time."
    assert w.bind("working time", rendered).start == rendered.index("working time")
    with pytest.raises(ValueError, match="driver mention"):
        w.bind("working time", "The method uses working time on adjusted hours.")


@pytest.mark.parametrize("field", ["judgment", "qualification", "driver"])
@pytest.mark.parametrize("subject", ["nonexistent", "volunteer growth"])
def test_saved_subject_cannot_be_replaced_or_borrowed_from_another_field(field, subject):
    selection, record, context = retained()
    declaration = record["fact_bindings"]["i"]["declaration"]
    claim = declaration["drivers"][0] if field == "driver" else declaration[field]
    claim["subject"] = subject
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection, record, context)


def test_two_owners_of_the_same_short_name_have_distinct_subjects_spans_and_proofs():
    d = example()
    d["judgment"].update(subject="Training capacity", arguments=[],
        wording=words("Can the training team's ", "capacity", " cover the schedule?"))
    d["qualification"].update(subject="Equipment capacity", modifiers=[],
        wording=words("Equipment ", "capacity", " depends on the donated items."))
    facts = compile_page(d)
    first, second = facts.decision, facts.limitation
    assert first.subject != second.subject
    assert first.mention.text == second.mention.text == "capacity"
    assert first.mention.start != second.mention.start
    assert first.mention.spelling == second.mention.spelling == "different"
    assert first.evidence[0].page == 5 and second.evidence[0].page == 6
    assert facts.bound_decision.direction_view(facts.narrative) == facts.narrative


@pytest.mark.parametrize("subject,spelling", [
    ("team", "exact"), ("Team", "casefold_equal"), ("Field team", "different")])
def test_link_is_authored_but_spelling_is_calculated_locally(subject, spelling):
    data = words("Can the ", "team", " deliver?")
    mention = Wording(**data).bind(subject, "Can the team deliver?")
    assert mention.link == "name" and mention.spelling == spelling
    with pytest.raises(ValueError):
        Wording(**data, spelling="exact")
    assert "literal" not in Wording.model_json_schema()["properties"]["link"]["enum"]
