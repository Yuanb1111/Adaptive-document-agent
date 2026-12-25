"""The writer can select whole source sentences, never supply text for a quote."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import PropertyMock, patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.chart_passages import ExhibitPassages
from adaptive_document_agent.agent.exhibit_author import planned_exhibits
from adaptive_document_agent.agent.exhibit_facts import compile_exhibit
from adaptive_document_agent.agent.exhibit_plan import plan_schema
from adaptive_document_agent.agent.exhibit_quotations import (
    checked_quotations, publication_notes, revision_notes, sentence_menu,
)
from adaptive_document_agent.agent.review_source_notes import with_source_notes
from adaptive_document_agent.agent.retained_analysis import SELECTION_CODE
from adaptive_document_agent.models import PresentationSlide
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.llm.exceptions import LLMResponseError
from adaptive_document_agent.validation.scoped_narrative_values import scoped_value_errors
from tests.test_exhibit_evidence_budget import strict_gateway
from tests.test_exhibit_plan import sample
from tests.test_topic_coverage_review import _observation

TEXT = "Grants included EUR 1.25 million of\nrestricted donations, subject to approval."
OTHER = "Funding for future projects remains uncertain."
PAGE = f"  {TEXT} {OTHER}  "


def passage(text=PAGE):
    return ExhibitPassages([dict(page=9, text=text)])


def menu(text=PAGE):
    source = passage(text)
    return sentence_menu(source, {k: v.text for k, v in source.items()})


def build(ids=("p9.1/1",), native=True):
    first, catalog, evidence, draft, copy = sample()
    source = ExhibitPassages([dict(page=1, text=first.pages[1]), dict(page=9, text=PAGE)])
    evidence.pages.extend(SimpleNamespace(page_number=n, text=text, tables=[]) for n, text in source.pages.items())
    draft["drivers"] = dict(sentence_ids=list(ids))
    del copy["driver_1"]
    gateway = strict_gateway(dict(a=draft), dict(a=copy))
    packet = dict(findings={"a": catalog}, original_passages={k: v.text for k, v in source.items()})
    with (patch.object(LLMGateway, "replays_responses", new_callable=PropertyMock, return_value=False),
          patch.object(gateway, "supports_strict_schema", return_value=native)):
        result = planned_exhibits(gateway, ["a"], {}, {"a": catalog}, source, evidence, packet, (), ())
    assert len(gateway.client.calls) == 2
    assert "display_sentences" in str(gateway.client.calls[0])
    assert "printed_source_sentences" in str(gateway.client.calls[1])
    assert "display_sentences" not in packet
    page, = type(result).model_validate_json(result.model_dump_json()).pages
    return page, source, evidence, catalog


def compile_case(page, source, evidence, catalog):
    return compile_exhibit(page, source, catalog["driver_periods"], evidence.endpoints["a"],
                           observations=evidence.observations, pages=evidence.pages)


@pytest.mark.parametrize("native", [True, False])
@pytest.mark.parametrize("ids", [["p9.1/1"], ["p9.1/1", "p9.1/2"]])
def test_verbatim_authoring_retains_original_span_and_independent_notes(ids, native):
    case = build(ids, native)
    page, source, evidence, _ = case
    compiled = compile_case(*case)
    assert not page.drivers and not compiled.drivers
    assert {p.page for p in compiled.proofs} == {1, 9}
    quotes = page.authorship.quotations
    assert [q.sentence_id for q in quotes] == ids
    assert quotes[0].text == TEXT
    assert all(source.pages[q.page][q.start:q.end] == q.text for q in quotes)
    record = dict(fact_bindings={"grants": compiled.record()})
    notes = publication_notes(record, "grants")
    assert notes == [dict(page=9, sentence=v) for v in (TEXT, OTHER)[:len(ids)]]
    assert not publication_notes(record, "another")
    result = SimpleNamespace(document=SimpleNamespace(pages=evidence.pages))
    parts, linked = with_source_notes([], {"a"}, notes, result, [], [], context_evidence=compiled.proofs)
    assert parts[0] == f'The source states, “{" ".join(TEXT.split())}”'
    assert linked == {"a"}
    record["review_source_notes"] = {"grants": [dict(page=1, sentence="Additional reviewed text.")]}
    assert publication_notes(record, "grants") == [*notes, *record["review_source_notes"]["grants"]]
    assert "review_source_notes" not in compiled.record()


def test_rewriter_repeats_a_review_disclosure_but_keeps_both_original_spans():
    from adaptive_document_agent.agent.exhibit_quotations import authored_notes
    record = dict(fact_bindings={"grants": compile_case(*build(["p9.1/1", "p9.1/2"])).record()})
    note = dict(page=9, sentence=" ".join(TEXT.split()), cells=[])
    record["review_source_notes"] = {"grants": [note]}
    original = deepcopy(record)
    assert list(authored_notes(record, "grants")) == [1]
    assert publication_notes(record, "grants") == [dict(page=9, sentence=OTHER), note]
    assert record == original
    for change in (dict(page=8), dict(sentence=TEXT.lower()), dict(cells=[{}]), dict(replaces=OTHER)):
        record["review_source_notes"]["grants"] = [{**note, **change}]
        assert len(publication_notes(record, "grants")) == 3


def test_rewriting_an_exhibit_preserves_only_its_own_missing_review_page_proofs():
    from adaptive_document_agent.agent.exhibit_revision import _reviewed_proofs
    a, b, c, d = (SimpleNamespace(page=i, text=str(i)) for i in (1, 2, 3, 4))
    old = SimpleNamespace(all_context_evidence=[a, b, c])
    notes = [dict(page=2), dict(page=3), dict(page=9)]
    assert _reviewed_proofs(old, [c, d], notes) == [c, d, b]
    assert _reviewed_proofs(old, [d], []) == [d]
    assert old.all_context_evidence == [a, b, c]


def test_author_change_validates_each_version_with_its_own_quotes_and_the_same_review():
    old = dict(fact_bindings={"grants": compile_case(*build()).record()})
    reviewed = dict(page=9, sentence=OTHER, cells=[])
    old["review_source_notes"] = {"grants": [reviewed]}
    new = deepcopy(old)
    new["fact_bindings"]["grants"]["authorship"]["quotations"] = []
    before, after = revision_notes(old, new, "grants")
    assert before == [dict(page=9, sentence=TEXT), reviewed]
    assert after == [reviewed]
    assert revision_notes(new, old, "grants") == (after, before)
    new["review_source_notes"]["grants"].clear()
    with pytest.raises(ValueError, match="independently reviewed"):
        revision_notes(old, new, "grants")


@pytest.mark.parametrize("text", [
    TEXT + " " + TEXT, TEXT[:-1], TEXT + " However, the award may lapse.",
    "This depends on a different grant.", "They may not be collected.",
    "Grants were paid; distributions remained conditional", "Revenue ... increased last year.",
    "Grants are subject to " + "multiple " * 80 + "terms.", "Only limited data.",
])
def test_partial_duplicate_or_dependent_source_not_offered(text):
    assert not menu(text)


def test_attached_limitation_remains_part_of_the_same_disclosure():
    text = "Grants were paid; distributions remained conditional."
    selected, = menu(text).values()
    assert selected.text == text


@pytest.mark.parametrize(("field", "value"), [
    ("start", 0), ("end", 4), ("page", 1), ("passage", "p1.1"),
    ("sentence_id", "p9.1/2"), ("text", TEXT.replace("1.25", "12.5")),
    ("text", TEXT.split(",")[0]+"."), ("text", TEXT.replace("EUR", "USD")),
])
def test_reloaded_quote_is_bound_to_every_physical_coordinate(field, value):
    case = build()
    auth = case[0].authorship
    auth.quotations[0] = auth.quotations[0].model_copy(update={field: value})
    with pytest.raises(ValueError, match="quotation|source sentence|physical page"):
        compile_case(*case)


def test_detached_original_rejected_even_if_serialized_quote_matches_catalog():
    case = build()
    case[2].pages[-1].text = PAGE.replace("restricted", "unrestricted")
    with pytest.raises(ValueError, match="physical page"):
        compile_case(*case)


def test_source_and_passage_must_match_at_offering_and_at_recheck():
    source = passage()
    with pytest.raises(ValueError, match="unchanged"):
        sentence_menu(source, {"p9.1": TEXT})
    source.spans["p9.1"] = (9, 0, 3)
    with pytest.raises(ValueError, match="coordinates"):
        sentence_menu(source, {"p9.1": source["p9.1"].text})
    case = build()
    plan = deepcopy(case[0].authorship.plan)
    plan.drivers.append(sample()[3]["drivers"][0])
    with pytest.raises(ValueError, match="separate"):
        checked_quotations(case[0].authorship.quotations, plan, case[1], case[2].pages)


def test_duplicate_choice_stops_before_wording():
    with pytest.raises(LLMResponseError, match="distinct"):
        build(("p9.1/1", "p9.1/1"))


@pytest.mark.parametrize("field", ["judgment","qualification"])
@pytest.mark.parametrize("drivers", [[], {"sentence_ids": ["p9.1/1"]}])
def test_topics_cannot_take_sentence_ids_even_for_a_direct_quote(field, drivers):
    plan = dict(sample()[3], drivers=drivers)
    for name in ("judgment","qualification"):
        plan[name]["passages"] = ["p9.1"]
    schema = plan_schema(["a"], fresh=True, quotations=menu(), passages={"p9.1": PAGE, "p9.2": OTHER})
    assert schema.wire_schema()["$defs"]["ExhibitParagraph"]["enum"] == ["p9.1","p9.2"]
    assert schema.model_validate(dict(a=plan)).a.judgment.passages == ["p9.1"]
    for value in ("p9.1/1","p9.3",TEXT):
        plan[field]["passages"] = [value]
        with pytest.raises(ValidationError):
            schema.model_validate(dict(a=plan))


def test_large_topic_index_preserves_full_catalogue_and_excludes_sentence_ids():
    keys = {f"p8.{i}": "untrusted text" for i in range(1,1201)}
    schema = plan_schema(["a"], fresh=True, quotations=menu(), passages=keys)
    assert "untrusted text" not in json.dumps(schema.wire_schema())
    plan = dict(sample()[3], drivers=[])
    for name in ("judgment","qualification"):
        plan[name]["passages"] = ["p8.1200"]
    assert schema.model_validate(dict(a=plan)).a.qualification.passages == ["p8.1200"]
    plan["qualification"]["passages"] = ["p8.1200/1"]
    with pytest.raises(ValidationError):
        schema.model_validate(dict(a=plan))


@pytest.mark.parametrize("ids", [[], ["p9.1/5"], [TEXT], ["p9.1/1"] * 3])
def test_only_closed_id_choices_no_supplied_quote_or_additional_claim(ids):
    schema = plan_schema(["a"], fresh=True, quotations=menu())
    plan = sample()[3]
    for payload in [dict(sentence_ids=ids), dict(sentence_ids=["p9.1/1"], text="Other terms.")]:
        with pytest.raises(ValidationError):
            schema.model_validate(dict(a=dict(plan, drivers=payload)))


def test_oversize_menu_keeps_last_choice_and_locally_rejects_unknown_ids():
    choices = {f"p9.1/{i}": i for i in range(1, 905)}
    schema = plan_schema(["a"], fresh=True, quotations=choices)
    schema.wire_schema()
    plan = sample()[3]
    def parse(key):
        return schema.model_validate(dict(a=dict(plan, drivers=dict(sentence_ids=[key])))).a
    assert parse("p9.1/904").bind(choices)[1] == [904]
    with pytest.raises(ValueError, match="Unknown"):
        parse("p9.1/905").bind(choices)
    with pytest.raises(ValidationError):
        parse(TEXT)


@pytest.mark.parametrize("fault", ["none", "marker_only", "different_text", "cells", "moved", "extra_claim"])
def test_endpoints_in_literal_disclosures_are_isolated_only_after_full_reconstruction(fault):
    sentence = "The local census reported volunteers increased to 42 members."
    q, = menu(sentence).values()
    record = {"fact_bindings": {"a": {"authorship": {"quotations": [q.model_dump()]}}}}
    result = SimpleNamespace(document=SimpleNamespace(pages=[
        SimpleNamespace(page_number=9, text=sentence, tables=[])]),
        validation_warnings=[SimpleNamespace(code=SELECTION_CODE, message=json.dumps(record))])
    quoted = f'The source states, “{sentence}”'
    bound = SimpleNamespace(reported_paragraphs=[quoted])
    slide = PresentationSlide(id="s", slide_type="analysis", title="Capacity", message="Study the roster.",
                              insight_ids=["a"], source_pages=[9], bullets=["Roster", quoted],
                              bullet_observation_ids=[[], []])
    rows = [_observation("Volunteers", "FY2024", 10), _observation("Places", "FY2024", 42)]
    context = {"s": bound}
    if fault == "marker_only":
        context = {}
    elif fault == "different_text":
        slide.bullets[1] = quoted.replace("local", "regional")
    elif fault == "cells":
        slide.bullet_observation_ids[1] = [rows[0].id]
    elif fault == "moved":
        slide.bullets.reverse()
    elif fault == "extra_claim":
        slide.bullets[0] = "Volunteers increased to 42."
    assert scoped_value_errors(slide, rows)
    errors = scoped_value_errors(slide, rows, result=result, plan=SimpleNamespace(), checked_context=context)
    assert bool(errors) == (fault != "none")
