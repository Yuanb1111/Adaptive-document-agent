"""Separate name recognition from mechanical spelling and citation checks."""
from io import BytesIO
import json
from types import SimpleNamespace

from pptx import Presentation
import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.publication import require_approved
from adaptive_document_agent.agent.guided.review import _review_batches
from adaptive_document_agent.agent.guided.source_names import (
    MissingNames, check_point_names, check_removed_names, check_review_names, name_correction, name_locations,
)
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import Point, Verdict
from adaptive_document_agent.services.pptx_export import build_presentation
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, paper


def point(name, ref="P4.1"):
    return Point(label="合同相对方", text=f"由{name}承担仓储费用。", kind="fact",
                 references=[ref], source_names=[name])


@pytest.mark.parametrize("printed,displayed", [
    ("Orchid Textiles", "兰花纺织"),
    ("North Shore", "北岸"),
    ("Windmill", "Wind"),
    ("CloudAtlas", "Atlas"),
    ("Atlas", "ATLAS"),
    ("Original Holdings", "OriginalHoldings"),
    ("辰海制造", "辰海工业"),
])
def test_reject_unprinted_names_including_translations_and_substrings(printed, displayed):
    proof = [SimpleNamespace(text="Supplier: " + printed)]
    with pytest.raises(ValueError, match="Names absent"):
        check_point_names(point(displayed), proof)
    check_point_names(point(printed), proof)


def test_literal_names_may_span_line_wraps_but_not_another_claim_or_reference():
    evidence = {"P4.1": "North\nShore (映雪物\n流) ships goods.", "P4.2": "南岗仓储提供场地。"}
    proof = [SimpleNamespace(text=evidence["P4.1"])]
    item = point("North Shore")
    item.text = "North Shore（映雪物流）负责运输。"
    item.source_names.append("映雪物流")
    check_point_names(item, proof)
    with pytest.raises(ValueError, match="verbatim"):
        item.source_names.append("南岗仓储")
        check_point_names(item, proof)
    split = [SimpleNamespace(text="Contact North"), SimpleNamespace(text="Shore managers")]
    with pytest.raises(ValueError, match="Names absent"):
        check_point_names(point("North Shore"), split)


def test_name_hints_respect_case_word_edges_and_the_actual_packet_without_assigning_proof():
    reading = SimpleNamespace(by_page={
        1: {"P1.1": "ATLAS provides transport.", "P1.2": "CloudAtlas is a new product.",
            "P1.3": "Atlas signs leases.", "P1.4": "Atlas owns equipment."},
        2: {"P2.1": "Atlas issues receipts."},
    })
    item = point("Atlas", "P1.1")
    with pytest.raises(MissingNames) as exc:
        check_point_names(item, [SimpleNamespace(text=reading.by_page[1]["P1.1"])])
    supplied = {"P1.1", "P1.2", "P1.4", "P2.1"}
    assert name_locations(reading, {1}, exc.value.names, references=supplied) == {"Atlas": ["P1.4"]}
    assert name_locations(reading, {1}, ["Atlas"]) == {"Atlas": ["P1.3", "P1.4"]}
    assert name_locations(reading, {1}, ["Atlas"], references=set()) == {"Atlas": []}
    assert item.references == ["P1.1"]


@pytest.mark.parametrize("slot", ["headline", "label", "text", "row"])
def test_interleaved_table_name_cannot_move_to_another_field_or_lose_its_declaration(slot):
    text = "Linden AG     North Shore    Pilot stage   Transport"
    name = "North Shore Transport"
    with pytest.raises(MissingNames):
        check_point_names(point(name), [SimpleNamespace(text=text)])
    msg = name_correction({name: [], "Linden AG": ["P5.1"]})
    assert name in msg and "other rows or columns" in msg and "P5.1" in msg
    p = point("Linden AG")
    row = SimpleNamespace(label="费用")
    page = SimpleNamespace(headline="仍在试点", rows=[row], points=[p])
    check_removed_names(page, {name})
    target, field = {"headline": (page, "headline"), "row": (row, "label")}.get(slot, (p, slot))
    setattr(target, field, "涉及" + name + "。")
    with pytest.raises(ValueError, match="No supplied passage"):
        check_removed_names(page, {name})
    # Another evidence packet may include a continuous spelling and permit a new citation.
    proof = [SimpleNamespace(text="Operated by North Shore Transport in the trial.")]
    check_point_names(point(name), proof)


def test_source_reviewer_has_to_verify_every_visible_occurrence_in_its_own_comment():
    evidence = {"P4.1": "Warehouse operated by Linnet.", "P4.2": "Shipper is Fennel."}
    a, b = point("Linnet"), point("Linnet", "P4.2")
    b.source_names = []  # independent reviewer still sees the actual words
    document = dict(proposal=dict(points=[p.model_dump() for p in (a, b)]),
                    visible=dict(points=[dict(label=p.label, text=p.text) for p in (a, b)]))
    vote = Verdict(key="logistics", accepted=True, reason="Checked")
    with pytest.raises(ValueError, match="Include"):
        check_review_names(document, vote, evidence.__getitem__)
    vote.checked_names = ["Linnet"]
    with pytest.raises(ValueError, match="point 2"):
        check_review_names(document, vote, evidence.__getitem__)
    vote.accepted = False
    check_review_names(document, vote, evidence.__getitem__)  # the objection goes to the author
    vote.accepted = True
    document["visible"]["points"][1]["text"] = "另一方负责运输。"
    check_review_names(document, vote, evidence.__getitem__)
    vote.checked_names.append("Fennel")
    with pytest.raises(ValueError, match="actual visible"):
        check_review_names(document, vote, evidence.__getitem__)


def test_source_reader_receives_all_name_disputes_together_and_cannot_sign_bad_spelling():
    items = {"delivery": point("北岸"), "payment": point("青枫")}
    packet = dict(requested={
        key: dict(proposal=dict(points=[item.model_dump()]),
                  visible=dict(points=[dict(label=item.label, text=item.text)]))
        for key, item in items.items()
    }, originals=[dict(page=4, passages={"P4.1": "North Shore and Maple."})])

    class Reader:
        settings = SimpleNamespace(stop_on_first_error=False)
        attempts = 0

        def generate_structured(self, messages, schema, **kwargs):
            self.attempts += 1
            if self.attempts > 1:
                assert all(f"{key} point 1" in messages[-1]["content"] for key in items)
            return schema(verdicts=[dict(key=key, accepted=self.attempts == 1, reason="Recheck name.",
                                        checked_names=item.source_names, edit_fields=["point_1"])
                                    for key, item in items.items()])

    gateway = Reader()
    result = SimpleNamespace(guided_report=SimpleNamespace(scanned=[4]))
    votes, seen = _review_batches(gateway, "source", result, [(packet, {4})])
    assert gateway.attempts == 2 and seen == {4}
    assert len(votes) == 2 and not any(v.accepted for v in votes)


def test_unprinted_alias_goes_back_to_writer_before_all_three_readers_and_notes():
    class Named(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            answer = super().generate_structured(messages, schema, **kwargs)
            op = schema.__name__
            if op == "OutlineCopy" and answer.pages[0].key == "company":
                item = answer.pages[0].points[0]
                if self.writes.count("company") == 1:
                    name = "派珀磨坊"
                else:
                    assert "Names absent" in messages[-1]["content"]
                    name = "Paper Mill"
                item.text = f"{name}的生产取决于用水许可。"
                item.source_names = [name]
            if op.endswith("Review"):
                shown = json.loads(messages[1]["content"].split("\n")[1])["requested"]["company"]
                assert "Paper Mill" in shown["visible"]["points"][0]["text"]
                assert shown["proposal"]["points"][0]["source_names"] == ["Paper Mill"]
                if op == "OutlineSourceReview":
                    next(v for v in answer.verdicts if v.key == "company").checked_names = ["Paper Mill"]
            return answer

    gateway = Named()
    content = paper()
    result = DocumentOrchestrator(gateway).analyse_pdf(content, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    assert gateway.writes.count("company") == 2
    deck = Presentation(BytesIO(build_presentation(result, source_pdf=content)))
    note = json.loads(deck.slides[1].notes_slide.notes_text_frame.text.partition("\n\nSource evidence\n")[0])
    assert note["points"][0]["source_names"] == ["Paper Mill"]
    item = result.guided_report.pages[0].points[0]
    item.source_names.clear()
    with pytest.raises(ValueError, match="approval"):
        require_approved(result)
