"""The slide is concise, but a supporting paragraph still gets every evidence and release check."""
from io import BytesIO
import json

import pytest
from pptx import Presentation

from adaptive_document_agent.agent.guided.fit_edit import assemble_fit, fit_schema
from adaptive_document_agent.agent.guided.slide_copy import authored_breaks, check_paragraphs
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_report import Gateway, analyse


SUPPORT = "材料日期为2025年3月，未说明用水许可何时续期。"


class DetailGateway(Gateway):
    note = SUPPORT
    separator = "\n"

    def __init__(self):
        super().__init__()
        self.seen = {}

    def generate_structured(self, messages, schema, **kwargs):
        packet = json.loads(messages[1]["content"].split("\n")[1])
        reply = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineCopy" and packet["section"]["key"] == "company":
            reply.pages[0].points[0].text += self.separator + self.note
            self.original = reply.pages[0]
        if schema.__name__.endswith("Review"):
            self.seen[schema.__name__] = packet["requested"]["company"]["visible"]["points"][0]
        return reply


@pytest.mark.parametrize("separator", ["\n", r"\n"])
def test_both_paragraphs_are_reviewed_signed_and_round_trip_separately(separator):
    gateway = DetailGateway()
    gateway.separator = separator
    result = analyse(gateway)
    assert is_complete(result), result.failure_details
    assert len(gateway.seen) == 3
    assert gateway.original.points[0].text == "生产取决于用水许可。" + separator + SUPPORT
    assert all(p["speaker_detail"] == SUPPORT and p["text"] == "生产取决于用水许可。"
               for p in gateway.seen.values())
    assert SUPPORT in result.report_markdown
    deck = Presentation(BytesIO(build_presentation(result)))
    slide = deck.slides[1]
    visible = "".join(s.text for s in slide.shapes if s.has_text_frame)
    assert "生产取决于用水许可。" in visible and SUPPORT not in visible
    frame = slide.notes_slide.notes_text_frame
    notes = json.loads(frame.text)
    assert notes["points"][0]["speaker_detail"] == SUPPORT
    assert notes["points"][0]["references"] == ["P1.1"]
    frame.text = frame.text.replace(SUPPORT, "已更换。")
    with pytest.raises(ValueError, match="source notes"):
        verify_guided_export(deck, result)
    result.guided_report.pages[0].points[0].text = "生产取决于用水许可。"
    assert not is_complete(result)


def test_ambiguous_markers_paths_and_decision_text_stay_verbatim():
    page = analyse(DetailGateway()).guided_report.pages[0]
    for text in (r"存储路径为 C:\new。", r"测试完成。\n等待批准。\n尚未投产。",
                 "测试完成。\n等待批准。" + r"\n尚未投产。"):
        page.points[0].text = text
        assert authored_breaks(page, "evidence") is page
    page.points[0].text = r"测试完成。\n等待正式批准。"
    assert authored_breaks(page, "conclusion") is page


def test_layout_repair_cannot_overwrite_or_move_numbers_from_the_note():
    page = analyse(DetailGateway()).guided_report.pages[0]
    targets = {"point_1": {"aim_characters": 22}}
    reply = fit_schema(page, targets)
    def adjust(text):
        patch = reply(point_1=dict(text=text, references=["P1.1"], additional_names=[]))
        return assemble_fit(page, targets, patch)
    assert adjust("生产需要用水许可。").points[0].text == "生产需要用水许可。\n" + SUPPORT
    with pytest.raises(ValueError, match="new number"):
        adjust("生产需要2025年用水许可。")


def test_a_number_in_the_note_still_needs_its_own_source():
    gateway = DetailGateway()
    gateway.note = "产量为987654吨。"
    result = analyse(gateway)
    assert not is_complete(result)
    assert "987654" in str(result.failure_details)


@pytest.mark.parametrize("kind,text", [
    ("synthesis", "暂不参与投资。\n等待商业进展。"),
    ("conclusion", "暂不参与投资。\n目前缺少定价。"),
    ("conclusion", r"暂不参与投资。\n目前缺少定价。"),
    ("introduction", r"测试完成。\n等待批准。\n尚未投产。"),
    ("evidence", "许可是前提。\n还需看续期。\n还需看条款。"),
    ("introduction", "缺少必要限定\n不能判断。"),
    ("risks", "许可是前提。\n还需看续期"),
])
def test_only_a_complete_supporting_paragraph_is_permitted(kind, text):
    with pytest.raises(ValueError):
        check_paragraphs(text, kind)
