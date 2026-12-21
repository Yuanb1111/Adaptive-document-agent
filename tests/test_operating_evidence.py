"""Operating activity, time and measured endpoints must keep their own evidence."""
from copy import deepcopy
import json
from types import SimpleNamespace as NS

import pytest

from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import declared_schema, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.reported_source_context import qualified_source_statement, reported_source_components
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from tests.test_exhibit_declarations import example, words, parse, ROWS, OPTIONS, ENDPOINTS
from tests.test_topic_coverage_review import _observation


SCOPE = "FY2019 to FY2020"
CAUSE = "fewer training sessions during the third quarter"
WHEN = "third quarter"
PROOF = ("Available hours fell from FY2019 to FY2020 because of fewer training\n"
         "sessions during the third quarter of the year.")
END_ONLY = PROOF.replace("from FY2019 to", "in")


def sources(proof=PROOF):
    return [dict(page=2, text="Annual totals cover all sites."),
            dict(page=3, text="Open sites can offer training."),
            dict(page=4, text=proof)]


def draft():
    data = example()
    data["judgment"].update(subject="Available hours", arguments=[], passages=["p2.1"],
        wording=words("Are ", "available hours", " adequate?"))
    data["qualification"].update(subject="Training", modifiers=[], passages=["p3.1"],
        wording=words("", "Training", " depends on site availability."))
    data["drivers"] = [dict(subject="Available hours", scope=SCOPE, passages=["p4.1"],
        wording=words("attributes the fall in ", "available hours",
                      " to fewer training sessions during the third quarter of the year."),
        relation=dict(kind="operating_cause", display_subject="Available hours", passage="p4.1",
                      source_subject="Available hours", source_activity=CAUSE, activity=CAUSE, timing=WHEN))]
    return data


def compile_claim(data=None, proof=PROOF, *, rows=ROWS, options=OPTIONS, endpoints=ENDPOINTS):
    return compile_exhibit(parse(data or draft()), ExhibitPassages(sources(proof)), options, endpoints,
                           observations={o.id:o for o in rows})


@pytest.mark.parametrize("proof,scope,shown", [
    (PROOF, SCOPE, SCOPE), (END_ONLY, SCOPE, "FY2020"), (PROOF, "FY2020", "FY2020"),
    (END_ONLY, "FY2020", "FY2020")])
def test_comparison_rows_never_supply_a_missing_start_to_the_attributed_cause(proof, scope, shown):
    data = draft()
    data["drivers"][0]["scope"] = scope
    before = deepcopy(data)
    assert declared_schema("f1", OPTIONS).model_validate(data).model_dump() == data
    compiled = compile_claim(data, proof)
    driver, = compiled.drivers
    fact, = compiled.explanations
    timing = fact.operating
    assert data == before and compiled.record()["declaration"] == before
    assert fact.scope == timing.financial_scope == scope
    assert fact.rows == ENDPOINTS[scope][0]
    assert timing.attributed_scope == driver.scope == shown
    assert fact.subject == "Available hours" and fact.relation == "reported_cause"
    assert timing.passage == "p4.1" and timing.source_activity.text == CAUSE.replace("training ", "training\n")
    assert timing.source_subject.text == "Available hours"
    assert timing.source_time.text == timing.timing.text == WHEN
    for part in (timing.source_subject, timing.source_activity, timing.source_time, timing.sentence):
        assert part.page == 4 and proof[part.start:part.end] == part.text
        assert timing.sentence.start <= part.start < part.end <= timing.sentence.end
    for part in (timing.activity, timing.timing, fact.mention):
        assert driver.description[part.start:part.end] == part.text
    assert driver.description == parse(data).drivers[0].description
    assert set(compiled.coordinates) == set(ENDPOINTS)
    visible = qualified_source_statement(driver)
    assert visible.startswith(f"For {shown}, ") and visible.count(WHEN) == 1
    remaining, reported = reported_source_components(compiled.narrative+" "+visible,
        driver.proof_quotes, periods=OPTIONS["single_periods"], declared=[driver])
    assert remaining == compiled.narrative and reported == [visible]


@pytest.mark.parametrize("change", [
    lambda d: d.update(scope="FY2019"),
    lambda d: d.update(scope="the reported measure"),
    lambda d: d.update(scope="FY2020 to FY2019"),
    lambda d: d.update(scope="third quarter"),
    lambda d: d.update(subject="Machine hours"),
    lambda d: d.update(relation="reported_context"),
    lambda d: d.update(relation="definition"),
    lambda d: d["relation"].update(display_subject="Machine hours"),
    lambda d: d["relation"].update(source_subject="Machine hours"),
    lambda d: d["relation"].update(source_activity="fewer shifts"),
    lambda d: d["relation"].update(activity="fewer shifts"),
    lambda d: d["relation"].update(activity="available hours"),
    lambda d: d["relation"].update(activity=WHEN),
    lambda d: d["relation"].update(activity="fewer training sessions"),
    lambda d: d["relation"].update(source_activity="fewer training sessions"),
    lambda d: d["relation"].update(timing="first quarter"),
    lambda d: d["relation"].update(passage="p2.1"),
    lambda d: d["wording"].update(mention="training hours"),
    lambda d: d["wording"].update(after=" to fewer training sessions for FY2020."),
    lambda d: d["wording"].update(after=" to fewer training sessions in the fourth quarter."),
    lambda d: d["wording"].update(after=" to fewer training sessions in the third quarter versus the previous quarter."),
    lambda d: d["wording"].update(after=" to fewer training sessions in the third quarter by five percent."),
    lambda d: d["wording"].update(after=" to fewer training sessions. They resumed in the third quarter."),
    lambda d: d["wording"].update(after=" to fewer training sessions in the third quarter and the fourth quarter."),
    lambda d: d["wording"].update(before="attributes the third quarter fall in ", after=" to fewer training sessions."),
])
def test_no_unsupported_scope_subject_cause_or_time(change):
    data = draft()
    change(data["drivers"][0])
    with pytest.raises(ValueError):
        compile_claim(data)


@pytest.mark.parametrize("proof", [
    PROOF.replace("FY2019", "FY2018"), PROOF.replace("FY2020", "FY2021"),
    PROOF.replace("from FY2019 to FY2020 ", ""),
    PROOF.replace("third quarter", "fourth quarter"),
    PROOF.replace("training", "service"), PROOF.replace("Available", "Training"),
    PROOF.replace("because of", ". Deliveries fell because of"),
    PROOF.replace("during", ". Deliveries resumed during"),
    PROOF.replace("from FY2019 to FY2020 ", "").replace("during", "in FY2020 during"),
    PROOF + " " + PROOF,
])
def test_a_single_causal_statement_must_own_the_dates_and_timing(proof):
    with pytest.raises(ValueError):
        compile_claim(proof=proof)


def test_time_of_the_reported_result_cannot_be_reassigned_to_the_cause():
    data = draft()
    data["drivers"][0]["relation"]["source_activity"] = "third quarter because of fewer sessions"
    with pytest.raises(ValueError):
        compile_claim(data, "Available hours fell in FY2020 during the third quarter because of fewer sessions.")
    data = draft()
    driver = data["drivers"][0]
    driver["wording"]["after"] = " during the third quarter because of a training shortage."
    driver["relation"]["activity"] = "third quarter because of a training shortage"
    with pytest.raises(ValueError):
        compile_claim(data)


def test_explicit_activity_uses_the_authors_proof_even_with_reordered_or_paraphrased_words():
    data = draft()
    driver = data["drivers"][0]
    driver["wording"]["after"] = " to a third quarter shortage of training sessions."
    driver["relation"]["activity"] = "a third quarter shortage of training sessions"
    facts = compile_claim(data, proof=END_ONLY)
    timing = facts.explanations[0].operating
    assert timing.activity.text == driver["relation"]["activity"]
    assert timing.source_activity.text.split() == CAUSE.split()
    assert timing.financial_scope == SCOPE and timing.attributed_scope == "FY2020"


@pytest.mark.parametrize("when", ["上半年", "第一季度", "第1季度"])
def test_chinese_activity_preceded_by_its_own_time_is_distinct_from_the_reported_date(when):
    rows = [_observation("可用工时", period, value) for period, value in [("FY2019", 90), ("FY2020", 60)]]
    endpoints = {}
    opts = driver_periods(NS(observations=rows, document=NS(pages=[])),
                          [o.id for o in rows], evidence=endpoints)
    proof = f"可用工时在 FY2020 下降，主要由于{when}培训场次减少。"
    data = draft()
    row = data["drivers"][0]
    row.update(subject="可用工时", wording=words("报告将", "可用工时", f"下降归因于{when}培训场次减少。"))
    event = when + "培训场次减少"
    row["relation"].update(display_subject="可用工时", source_subject="可用工时", timing=when,
                           source_activity=event, activity=event)
    def compile_copy():
        return compile_claim(data, proof, rows=rows, options=opts, endpoints=endpoints)
    facts = compile_copy()
    assert facts.explanations[0].operating.source_time.text == when and facts.drivers[0].scope == "FY2020"
    driver, = facts.drivers
    visible = qualified_source_statement(driver)
    feedback = {}
    remaining, reported = reported_source_components(facts.narrative+" "+visible, driver.proof_quotes,
        periods=opts["single_periods"], declared=[driver], binding_feedback=feedback)
    assert reported == [visible] and remaining == facts.narrative, feedback
    saved = type(driver).model_validate_json(driver.model_dump_json())
    assert not saved.operating_conditions(saved.description)
    if when == "第1季度":
        for edited in [saved, driver.model_copy(update={"description": driver.description+"增加20%。"}),
                       driver.model_copy(update={"quote":driver.quote.model_copy(update={"page":7})})]:
            _, accepted = reported_source_components(facts.narrative+" "+qualified_source_statement(edited),
                edited.proof_quotes, periods=opts["single_periods"], declared=[edited])
            assert not accepted
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":opts})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=[saved], companion_ids=[])
    selected = NS(decisions=[NS(page=page, insight_id="i", reason=facts.decision.text)])
    display = (NS(observations=rows, document=NS(pages=[])), [o.id for o in rows])
    restored_decisions(selected, record, dict(source_pages=sources(proof)), displays={"i":display})
    assert saved.operating_conditions(saved.description) == driver.operating_conditions(driver.description)
    assert reported_source_components(facts.narrative+" "+visible, saved.proof_quotes,
        periods=opts["single_periods"], declared=[saved]) == (facts.narrative, [visible])
    row["wording"]["after"] = f"下降归因于{when}培训场次减少20%。"
    with pytest.raises(ValueError):
        compile_copy()
    row.update(relation="reported_cause", wording=words("报告将", "可用工时", f"下降归因于{event}。"))
    assert compile_copy().explanations[0].operating.source_activity.text == "培训场次减少"


def old_copy():
    data = draft()
    data["drivers"][0].update(subject="The decrease in available hours", relation="reported_cause",
        wording=words("attributes the decrease in available hours to ", "lower member bookings",
                      ", consistent with seasonality in the third quarter of the year.", "paraphrase"))
    return data


OLD_PROOF = ("The decrease in available hours in FY2020 was caused by decreased bookings "
             "from members in the third quarter of the year, reflecting seasonality.")


def test_older_declaration_separates_its_cause_mention_from_the_semantic_subject():
    facts = compile_claim(old_copy(), OLD_PROOF)
    fact, = facts.explanations
    assert fact.operating.source_subject.text == "available hours"
    assert fact.operating.activity.text == fact.mention.text == "lower member bookings"
    assert fact.operating.source_activity.text == "decreased bookings from members"
    assert fact.operating.source_time.text == "third quarter"
    assert fact.scope == SCOPE and facts.drivers[0].scope == "FY2020"


@pytest.mark.parametrize("field,change", [
    ("mention", "higher member bookings"), ("mention", "lower member shipments"),
    ("mention", "lower bookings to members"), ("mention", "not lower member bookings"),
    ("before", "attributes the increase in available hours to "),
    ("before", "attributes the decrease in service fees to "),
    ("after", " in the first quarter of the year."),
])
def test_older_declaration_cannot_borrow_another_activity_or_reverse_a_direction(field, change):
    data = old_copy()
    data["drivers"][0]["wording"][field] = change
    with pytest.raises(ValueError):
        compile_claim(data, OLD_PROOF)


def test_duplicate_scope_rows_are_disambiguated_by_declared_display_owner():
    other = [_observation("Machine hours", "FY2019", 120), _observation("Machine hours", "FY2020", 140)]
    rows = ROWS + other
    evidence = {}
    opts = driver_periods(NS(observations=rows, document=NS(pages=[])),
                          [o.id for o in ROWS], [o.id for o in other], evidence=evidence)
    facts = compile_claim(rows=rows, options=opts, endpoints=evidence)
    assert facts.explanations[0].rows == tuple(o.id for o in ROWS)
    with pytest.raises(ValueError, match="series"):
        compile_exhibit(parse(draft()), ExhibitPassages(sources()), opts, evidence)
    broken = deepcopy(evidence)
    broken[SCOPE] = [(ROWS[0].id, other[1].id)]
    with pytest.raises(ValueError):
        compile_claim(rows=rows, options=opts, endpoints=broken)


def retained():
    facts = compile_claim(proof=END_ONLY)
    rec = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs,
              source_context=list(facts.drivers), companion_ids=[])
    selected = NS(decisions=[NS(page=page, insight_id="i", reason=facts.decision.text)])
    display = (NS(observations=ROWS, document=NS(pages=[])), [o.id for o in ROWS])
    return selected, rec, dict(source_pages=sources(END_ONLY)), {"i":display}


@pytest.mark.parametrize("key", ["source_activity", "source_subject", "source_time", "sentence",
                                 "activity", "timing", "attributed_scope", "financial_scope", "passage"])
def test_restore_recompiles_operating_proofs_and_spans(key):
    selected, rec, context, displays = retained()
    assert "i" in restored_decisions(selected, rec, context, displays=displays)
    timing = rec["fact_bindings"]["i"]["drivers"][0]["explanation"]["operating"]
    if isinstance(timing[key], str):
        timing[key] += "x"
    else:
        timing[key]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        restored_decisions(selected, rec, context, displays=displays)


@pytest.mark.parametrize("mutation", ["published", "rows", "periods", "quote"])
def test_restored_ownership_does_not_follow_edited_periods(mutation):
    selected, rec, context, displays = retained()
    saved = rec["fact_bindings"]["i"]
    if mutation == "published":
        page = selected.decisions[0].page
        page.source_context[0] = page.source_context[0].model_copy(update={"scope":SCOPE})
    elif mutation == "rows":
        saved["drivers"][0]["explanation"]["rows"].reverse()
    elif mutation == "periods":
        saved["periods"][SCOPE][0]["rows"].reverse()
    else:
        context["source_pages"][-1]["text"] = END_ONLY.replace("third", "first")
    with pytest.raises(ValueError):
        restored_decisions(selected, rec, context, displays=displays)


def test_hypothetical_activity_event_is_owned_by_its_own_evidence_and_no_other_occurrence():
    data = draft()
    data["judgment"].update(subject="Staffing adequacy",
        wording=words("Would staffing suffice if ", "demand rises", " during service expansion?", "paraphrase"),
        arguments=[dict(phrase="demand rises", term="rises", passage="p2.1", role="hypothetical_input")])
    for correct in (True, False):
        pages = sources()
        pages[0 if correct else 1]["text"] = "Demand can vary during service expansion."
        facts = compile_exhibit(parse(data), ExhibitPassages(pages), OPTIONS, ENDPOINTS)
        slide = PresentationSlide(id="i", slide_type="analysis", title="Staff",
            message=facts.narrative+" Available hours showed expansion.")
        issues = ClaimValidator().validate_slide(slide, ROWS, judgment=facts.bound_decision)
        expected = {slide.message.rindex("expansion")}
        if not correct:
            expected.add(slide.message.index("expansion"))
        assert {i.claim_start for i in issues} == expected
