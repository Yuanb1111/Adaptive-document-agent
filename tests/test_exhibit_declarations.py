"""Only declared arguments can be separated from independent measured comparisons."""
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

from adaptive_document_agent.agent.chart_driver_periods import driver_periods
from adaptive_document_agent.agent.chart_interpretation import ChartInterpretation, write_selected_exhibits
from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_declarations import DeclaredExhibit, restored_decisions
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.retained_page_sources import BoundAuthoredContext
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.services.llm import LLMGateway, LLMSettings
from adaptive_document_agent.services.llm.litellm_provider import LiteLLMProvider
from adaptive_document_agent.validation.claim_validator import ClaimValidator
from adaptive_document_agent.validation.presentation_direction_evidence import validate_displayed_claims
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_topic_coverage_review import _observation


PAGES = [dict(page=5, text="New staff would be needed to reach other communities."),
         dict(page=6, text="The outreach expansion program uses donated equipment.")]
ROWS = [_observation("Available hours", "FY2019", 410), _observation("Available hours", "FY2020", 230)]
ENDPOINTS = {}
OPTIONS = driver_periods(NS(observations=ROWS, document=NS(pages=[])), [o.id for o in ROWS], evidence=ENDPOINTS)


def words(before, mention, after, link="name"):
    return dict(before=before, mention=mention, after=after, link=link)


def example():
    return dict(judgment=dict(
        wording=words("Can ", "volunteer growth", " cover outreach while expanding beyond current sites?"),
        subject="volunteer growth", role="feasibility_test", passages=["p5.1"],
        arguments=[dict(phrase="volunteer growth", term="growth", role="hypothetical_input", passage="p5.1"),
                   dict(phrase="expanding beyond current sites", term="expanding", role="proposed_activity",
                        passage="p5.1")]),
        qualification=dict(wording=words("The outreach-expansion program relies on ", "donated equipment", "."),
            subject="donated equipment", role="source_condition", passages=["p6.1"],
            modifiers=[dict(phrase="outreach-expansion", term="expansion", role="activity_name", passage="p6.1")]),
        drivers=[dict(subject="equipment", wording=words("The report describes ", "equipment", " donations."),
                      scope=OPTIONS["context_only"], relation="reported_context", passages=["p6.1"])])


def parse(data):
    return ChartInterpretation(finding="f1", **DeclaredExhibit.model_validate(data).copy_fields())


def compile_page(data):
    return compile_exhibit(parse(data), ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)


def test_wire_to_slide_keeps_local_subjects_and_exact_raw_evidence_without_grammar():
    gateway = strict_gateway(dict(f1=example()))
    response = write_selected_exhibits(gateway, [], ["f1"], {}, catalog={"f1":dict(rows=[],driver_periods=OPTIONS)})
    page, = response.pages
    with patch("adaptive_document_agent.agent.exhibit_facts.objective_facts", side_effect=AssertionError):
        facts = compile_exhibit(page, ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)
    assert facts.decision.subject == "volunteer growth"
    assert [ref.page for ref in facts.decision.evidence] == [5]
    assert [ref.page for ref in facts.limitation.evidence] == [6]
    assert facts.explanations[0].subject == "equipment"
    assert facts.explanations[0].relation == "reported_context"
    assert [f.relation for f in facts.objectives] == ["hypothetical_input", "proposed_activity"]
    assert len(gateway.client.calls) == 1
    original = facts.narrative
    slide = PresentationSlide(id="s", slide_type="analysis", title="Available hours",
                              message=original, bullets=[original], observation_ids=[r.id for r in ROWS])
    plan = NS(slides=[slide])
    assert ClaimValidator().validate_slide(slide, ROWS)
    bound = BoundAuthoredContext(original, [], [], facts.bound_decision)
    assert not validate_displayed_claims(ClaimValidator(), slide, ROWS, plan, {}, checked_context={"s":bound})
    assert slide.message == slide.bullets[0] == original
    assert len(facts.bound_decision.direction_view(original)) == len(original)


def test_native_schema_is_closed_and_every_field_including_empty_lists_is_required():
    settings = LLMSettings(provider="openai", model="gpt-6-luna", stop_on_first_error=True)
    client = LiteLLMProvider(settings)
    gateway = LLMGateway(client, settings, cache_enabled=False)

    def fake_completion(messages, **kwargs):
        transport = kwargs["response_format"]["json_schema"]
        schema = transport["schema"]
        assert transport["strict"] and 0 < kwargs["max_tokens"] <= 32768
        allocated.append(kwargs["max_tokens"])
        for model, fields, annotations in (
            ("BoundDriver_f1", ("scope", "relation"), ()),
            ("DecisionTest", ("role",), ("arguments",)),
            ("Qualification", ("role",), ("modifiers",)),
        ):
            keys = list(schema["$defs"][model]["properties"])
            prose = keys.index("wording")
            assert all(keys.index(k) < prose for k in ("passages", "subject", *fields))
            assert all(keys.index(k) > prose for k in annotations)
        for obj in (schema, *schema["$defs"].values()):
            assert obj["additionalProperties"] is False
            assert set(obj["required"]) == obj["properties"].keys()
        assert "arguments" in schema["$defs"]["DecisionTest"]["required"]
        assert "modifiers" in schema["$defs"]["Qualification"]["required"]
        assert "FY2019 to FY2020" in schema["$defs"]["BoundDriver_f1"]["properties"]["scope"]["enum"]
        msg = NS(content=json.dumps(dict(f1=example())))
        return NS(choices=[NS(message=msg, finish_reason="stop")], usage=None)

    allocated = []
    with patch.object(client, "_completion", fake_completion):
        reply = write_selected_exhibits(gateway, [], ["f1"], {},
            catalog={"f1":dict(rows=[], driver_periods=OPTIONS)})
    assert reply.pages[0].declaration.model_dump() == example()
    assert allocated == [gateway.usage[0]["reasoning_policy"]["budget"]["limit"]]


@pytest.mark.parametrize("change", [
    lambda d: d["judgment"].pop("arguments"),
    lambda d: d["judgment"].update(role="historical_change"),
    lambda d: d["judgment"].pop("subject"),
    lambda d: d["judgment"].update(passages=["p8.1"]),
    lambda d: d["qualification"].update(subject=" "),
    lambda d: d["qualification"]["modifiers"][0].update(passage="p5.1"),
    lambda d: d["qualification"].update(passages=["p5.1"]),
    lambda d: d["judgment"]["arguments"][0].update(passage="p6.1"),
    lambda d: d["judgment"]["arguments"][0].update(phrase="other growth"),
    lambda d: d["judgment"]["arguments"][0].update(term="grow"),
    lambda d: d["judgment"]["arguments"][0].update(term="volunteer growth"),
    lambda d: d["judgment"]["arguments"][0].update(start=4, end=20),
    lambda d: d["judgment"]["arguments"].append(d["judgment"]["arguments"][0]),
    lambda d: d["judgment"]["wording"].update(after=" offset volunteer growth while expanding beyond current sites?"),
    lambda d: d["judgment"]["wording"].update(after=" of five percent cover outreach while expanding beyond current sites?"),
    lambda d: d["judgment"]["wording"].update(after=" in 2023 cover outreach while expanding beyond current sites?"),
    lambda d: d["judgment"]["wording"].update(after=" year-on-year cover outreach while expanding beyond current sites?"),
    lambda d: d["drivers"][0].pop("subject"),
    lambda d: d["drivers"][0].update(scope="FY2018 to FY2020"),
])
def test_reject_missing_swapped_and_overbroad_declarations(change):
    data = example()
    change(data)
    with pytest.raises(ValueError):
        compile_page(data)


def test_exact_source_modifier_cannot_borrow_another_fields_matching_words():
    data = example()
    data["qualification"]["modifiers"][0]["passage"] = "p5.1"
    data["qualification"]["passages"].append("p5.1")
    with pytest.raises(ValueError, match="literal source"):
        compile_page(data)


def test_repeated_direction_in_qualification_caption_title_and_separate_bullet_is_checked():
    data = example()
    data["qualification"]["wording"]["after"] += " Available hours showed growth."
    facts = compile_page(data)
    text = facts.narrative + " Available hours increased from FY2019 to FY2020."
    slide = PresentationSlide(id="s", slide_type="analysis", title="Available hours increased",
        message=text, bullets=[text, "Available hours increased."], observation_ids=[r.id for r in ROWS])
    errors = validate_displayed_claims(ClaimValidator(), slide, ROWS, NS(slides=[slide]), {},
        checked_context={"s":BoundAuthoredContext(text, [], [], facts.bound_decision)})
    assert {e.target_component for e in errors} == {"title", "bullet", "message"}
    assert {e.bullet_index for e in errors if e.target_component == "bullet"} == {0, 1}
    assert {e.claim_start for e in errors if e.target_component == "message"} == {
        text.rindex("growth"), text.rindex("increased")}


def test_publication_recompiles_exact_spans_and_rejects_tampering():
    facts = compile_page(example())
    record = json.loads(json.dumps(dict(fact_bindings={"i":facts.record()}, driver_periods={"i":OPTIONS})))
    page = NS(message=facts.narrative, all_context_evidence=facts.proofs, source_context=facts.drivers)
    selection = NS(decisions=[NS(insight_id="i", reason=facts.decision.text, page=page)])

    def restore():
        return restored_decisions(selection, record, dict(source_pages=PAGES))

    assert restore()["i"] == facts.bound_decision
    page.message = page.message.replace("donated", "leased")
    assert not restore()
    page.message = facts.narrative
    page.all_context_evidence = facts.proofs[:1]
    with pytest.raises(ValueError, match="proof"):
        restore()
    page.all_context_evidence = facts.proofs
    record["fact_bindings"]["i"]["objectives"][0]["start"] += 1
    with pytest.raises(ValueError, match="Stale"):
        restore()
    item = parse(example())
    item.qualification += " Extra claim."
    with pytest.raises(ValueError, match="changed"):
        compile_exhibit(item, ExhibitPassages(PAGES), OPTIONS, ENDPOINTS)
