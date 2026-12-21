"""The writer's full body and the legacy segmented copy share one verified span."""
from copy import deepcopy
from types import SimpleNamespace as NS
import json

import pytest

from adaptive_document_agent.agent.chart_exhibit_evidence import DisplayEvidence
from adaptive_document_agent.agent.chart_interpretation import write_selected_exhibits
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_wording import FullWording
from tests.test_exhibit_declarations import example, parse, words, PAGES, OPTIONS, ENDPOINTS
from tests.test_exhibit_evidence_budget import strict_gateway


def complete(body, mention, link="name"):
    return dict(body=body, mention=mention, link=link)


def sample():
    data = example()
    data["judgment"].update(subject="Available hours", arguments=[],
        wording=complete("Can available hours cover new shifts?", "available hours"))
    data["qualification"].update(subject="Staff availability", modifiers=[],
        wording=complete("The roster lists permanent staff. Permanent staff are one group.", "Permanent staff"))
    data["drivers"][0].update(subject="Training grants",
        wording=complete("reports that training grants fund new equipment.", "training grants"))
    return data


def compile_record(data):
    return compile_exhibit(parse(data), ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)


def test_native_writer_accepts_only_whole_prose_in_schema_and_reopens_all_fields():
    data = sample()
    schema = declared_schema("f1", OPTIONS).model_json_schema()["$defs"]
    for field in ("DecisionTest", "Qualification", "BoundDriver_f1"):
        assert schema[field]["properties"]["wording"] == {"$ref":"#/$defs/FullWording"}
    assert "Wording" not in schema
    gateway = strict_gateway({"f1":data})
    reply = write_selected_exhibits(gateway, [], ["f1"], {}, catalog={"f1":dict(rows=[],driver_periods=OPTIONS)})
    facts = compile_exhibit(reply.pages[0], ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)
    assert facts.record()["declaration"] == data
    for original, fact in zip((data["judgment"],data["qualification"],data["drivers"][0]),
                              (facts.decision,facts.limitation,*facts.explanations),strict=True):
        assert fact.subject == original["subject"]
        assert fact.text == original["wording"]["body"]
        assert fact.text[fact.mention.start:fact.mention.end] == original["wording"]["mention"]
    assert facts.limitation.mention.start == facts.limitation.text.index("Permanent staff")
    check_reopen(facts)


def check_reopen(facts):
    saved = json.loads(json.dumps(dict(fact_bindings={"x":facts.record()},driver_periods={"x":OPTIONS})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=facts.drivers)
    selection = NS(decisions=[NS(insight_id="x", reason=facts.decision.text, page=page)])
    context = dict(source_pages=PAGES)
    assert restored_decisions(selection, saved, context)["x"] == facts.bound_decision
    saved["fact_bindings"]["x"]["qualification"]["mention"]["start"] -= 1
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selection, saved, context)


@pytest.mark.parametrize("before,after", [
    ("Can", " cover new shifts?"), ("Can ", "cover new shifts?"), ("Can", "cover new shifts?"),
    ("Can ", " cover new shifts?")])
def test_legacy_insertions_are_field_local_keep_raw_input_and_shift_every_downstream_offset(before,after):
    data = sample()
    data["judgment"]["wording"] = words(before, "available hours", after)
    data["qualification"]["wording"] = words("The roster lists permanent staff. ", "Permanent staff", "are one group.")
    data["drivers"][0]["wording"] = words("reports that", "training grants", "fund new equipment.")
    original = deepcopy(data)
    facts = compile_record(data)
    clean = compile_record(sample())
    assert facts.bound_decision == clean.bound_decision
    assert facts.explanations == clean.explanations
    assert facts.record()["declaration"] == data == original
    display = DisplayEvidence((), "", "").bind(parse(data), [], facts)
    assert not display.problems and display.message(facts.narrative) == clean.narrative
    check_reopen(facts)


@pytest.mark.parametrize("body,mention", [
    ("The workshop supports work.", "work"), ("The users’ roster is ready.", "users"),
    ("Can part-time staff join?", "part-time staff"), ("考勤系统能否记录工时？", "工时"),
    ("Können die Gäste bleiben?", "Gäste"), ("Can a café open?", "café"),
    ("The site, including staff, is ready.", "staff")])
def test_full_prose_preserves_compounds_unicode_and_punctuation(body,mention):
    wording = FullWording(**complete(body, mention))
    anchor = wording.bind(mention, body)
    assert body[anchor.start:anchor.end] == mention
    assert body == wording.text


@pytest.mark.parametrize("body,mention", [
    ("Staffare present.", "Staff"), ("Canstaff return?", "staff"),
    ("Report A123 is overdue.", "A12"), ("43 seats", "3 seats"),
    ("The volunteer volunteers.", "volun"), ("Lab staff use lab staff rooms.", "staff"),
    ("Rates climbed.", "Prices"), ("The team works.", " team")])
def test_never_repair_a_partial_or_ambiguous_mention_in_complete_prose(body, mention):
    with pytest.raises(ValueError):
        FullWording(**complete(body,mention)).bind(mention, body)


@pytest.mark.parametrize("field", ["judgment","qualification","driver"])
def test_whole_and_fragmented_forms_cannot_be_combined(field):
    d = sample()
    stmt = d[field] if field != "driver" else d["drivers"][0]
    stmt["wording"]["before"] = "Can "
    with pytest.raises(ValueError):
        compile_record(d)


@pytest.mark.parametrize("parts", [
    words("Reports mis", "equipment", " deliveries."),
    words("Do ", "available hours", "s change?"),
    words("Can ", "available hours", "33 change?"),
    words("Can ", "available hours", "change?", "reference"),
    words("Can ", "available hours", "change?", "aspect"),
    words("Can ", "available hours", "change?", "paraphrase"),
    words("Can ", "unconfirmed phrases", "change?"),
])
def test_legacy_requires_independent_whole_name_and_safe_non_numeric_edges(parts):
    d = sample()
    d["judgment"]["wording"] = parts
    with pytest.raises(ValueError):
        compile_record(d)


def test_term_positions_are_computed_after_composition_and_do_not_repair_new_prose():
    data = example()
    data["judgment"]["wording"] = words("Can", "volunteer growth", "cover outreach while expanding beyond current sites?")
    facts = compile_record(data)
    assert facts.bound_decision == compile_record(example()).bound_decision
    assert all(facts.decision.text[a.start:a.end] == a.text for a in facts.objectives)
    bad = parse(data).model_copy(update={"judgment":facts.decision.text})
    with pytest.raises(ValueError):
        DisplayEvidence((), "", "").bind(bad, [], facts)
