"""Only the spelling of an already cited percentage may gain trailing decimal zeros."""
import json
from types import SimpleNamespace

import pymupdf
import pytest

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.guided.printed_precision import restore_printed_percentages
from adaptive_document_agent.agent.guided.reading import MissingNumbers, Reading, check_literals
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import PageDraft
from adaptive_document_agent.services.pipeline_completion import is_complete
from tests.test_guided_report import Gateway, paper


def sample(copy, source):
    document = SimpleNamespace(pages=[SimpleNamespace(page_number=1, text=source),
                                      SimpleNamespace(page_number=2, text="Other contracts: 7.000%")], outline=[])
    reading = Reading(document, [1, 2])
    draft = PageDraft(key="orders", headline="订单履约率为7%", display="text", rows=[], evidence_note="原始条款。",
                      points=[dict(label="合同", text=copy, kind="fact", references=["P1.1"]),
                              dict(label="限制", text="其他协议涉及7%的比例。", kind="fact", references=["P2.1"])])
    return draft, reading


def test_restore_only_from_each_points_citations_before_layout_and_review():
    original, reading = sample("比率为7%、12.5％及0%，增长10%。", "Rates: 7.0%, 12.500%, 0.0% and 10%.")
    revised = restore_printed_percentages(original, reading, {1, 2})
    assert revised.points[0].text == "比率为7.0%、12.500％及0.0%，增长10%。"
    assert revised.points[1].text == "其他协议涉及7.000%的比例。"
    assert revised.headline == original.headline  # two different spellings in the body
    assert original.points[0].text.startswith("比率为7%、")
    for point in revised.points:
        check_literals(point.text, reading.resolve(point.references))
    assert restore_printed_percentages(revised, reading, {1, 2}) == revised
    with pytest.raises(ValueError, match="scope"):
        restore_printed_percentages(original, reading, {1})


@pytest.mark.parametrize("copy,source", [
    ("首项比例为7%。", "Two rates: 7.0% or 7.00%"),
    ("首项比例为7%。", "Another rate: 7.01%"),
    ("首项比例为7%。", "Another rate: 70.0%"),
    ("首项比例为7%。", "Another rate: 0.07"),
    ("首项比例为7.00%。", "Another rate: 7.0%"),
    ("购入7份协议。", "Another rate: 7.0%"),
    ("需付7,000元。", "Payment 7.0%"),
    ("比例为7%。", "Rate: −7.00%"),
    ("比例为-7%。", "Rate: +7.00%"),
    ("比例为7%。", "Rate: (7.00%)"),
    ("比例为（7%）。", "Rate: 7.00%"),
])
def test_does_not_borrow_round_infer_units_or_weaken_the_literal_check(copy, source):
    original, reading = sample(copy, source)
    edited = restore_printed_percentages(original, reading, {1, 2})
    assert edited.points[0].text == copy
    with pytest.raises(MissingNumbers):
        check_literals(copy, reading.resolve(["P1.1"]))


def test_signed_percentages_keep_separate_cited_spellings_without_changing_the_sign():
    original, reading = sample("变动为−7%和+7%，另列（7%）。", "Rates: +7.0%, −7.00%, (7.000%).")
    edited = restore_printed_percentages(original, reading, {1, 2})
    assert edited.points[0].text == "变动为−7.00%和+7.0%，另列（7.000%）。"
    check_literals(edited.points[0].text, reading.resolve(["P1.1"]))


def test_every_reviewer_receives_the_same_precision_as_the_published_text():
    class PercentGateway(Gateway):
        def generate_structured(self, messages, schema, **kwargs):
            reply = super().generate_structured(messages, schema, **kwargs)
            packet = json.loads(messages[1]["content"].split("\n")[1])
            if schema.__name__ == "OutlineCopy" and packet["section"]["key"] == "company":
                reply.pages[0].headline = "用水成本占比为8%"
                reply.pages[0].points[0].text = "用水成本占比为8%。"
            if schema.__name__.endswith("Review"):
                visible = packet["requested"]["company"]["visible"]
                assert visible["headline"] == "用水成本占比为8.00%"
                assert visible["points"][0]["text"] == "用水成本占比为8.00%。"
            return reply

    with pymupdf.open(stream=paper(), filetype="pdf") as pdf:
        pdf[0].insert_text((48, 154), "Water cost share: 8.00%.")
        content = pdf.tobytes()
    gateway = PercentGateway()
    result = DocumentOrchestrator(gateway).analyse_pdf(content, report_outline=load_outline("investment-review"))
    assert is_complete(result), result.failure_details
    assert gateway.writes.count("company") == 1
    company = next(page for page in result.guided_report.pages if page.key == "company")
    assert company.points[0].text == "用水成本占比为8.00%。"
