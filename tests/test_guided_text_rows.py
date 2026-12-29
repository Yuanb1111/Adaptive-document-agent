"""A mixed-script paragraph may use a neighbouring row's free space, never its content."""
import io

import pymupdf
import pytest
from pptx import Presentation
from pptx.util import Inches
from pydantic import ValidationError

from adaptive_document_agent.agent.guided import load_outline
from adaptive_document_agent.agent.orchestrator import DocumentOrchestrator
from adaptive_document_agent.models.outline import Point
from adaptive_document_agent.services.guided_render import verify_guided_export
from adaptive_document_agent.services.guided_typography import body_lines, text_heights
from adaptive_document_agent.services.pipeline_completion import is_complete
from adaptive_document_agent.services.pptx_export import build_presentation
from tests.test_guided_report import Gateway, paper


PARAGRAPHS = [
    "纸厂生产依赖用水许可。确定交货进度前，需要对照许可续期日期和客户的交付要求，核实停产期间能否履约、延期是否给客户带来额外的解约权，以及订单取消后谁承担已发生成本。",
    ("Paper Mill Services Limited 为纸厂提供设备检修、废水处理和安全检测。Mill Operations Limited "
     "负责日常排产和现场验收，服务价格由双方参考历史合同与独立供应商报价协商确定。框架合同按年度续签，"
     "客户可按约取消尚未履行的订单。采购量还受设备检修周期和生产许可续期进度影响，年度采购上限不能直接当作已签订单或实际收入。"
     "评估相关业务能否维持时，还应逐笔核查已验收的服务和相应的实际支付凭证。"),
    "客户可以取消合同。评估订单能否转化为可持续收入，需要核对取消权具体何时失效，检查已交付订单是否完成验收，并对照实际回款记录判断客户取消订单对收入和经营现金流的影响。",
]


class MixedText(Gateway):
    def generate_structured(self, messages, schema, **kwargs):
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineRoutes":
            next(r for r in answer.routes if r.key == "company").checks = [self.check]
        if schema.__name__ == "OutlineCopy" and answer.pages[0].key == "company":
            draft = answer.pages[0]
            draft.points = [Point(label=label, text=copy, kind="interpretation", references=refs)
                            for label, copy, refs in zip(["生产限制", "采购与定价", "订单转化"], PARAGRAPHS,
                                                       [["P1.1", "P2.1"], ["P1.1", "P2.1"], ["P2.1"]], strict=True)]
        return answer


def mixed_text_report():
    with pymupdf.open(stream=paper(), filetype="pdf") as pdf:
        pdf[0].insert_text((40, 140), "Paper Mill Services Limited provides maintenance, wastewater treatment\n"
                           "and safety testing. Mill Operations Limited schedules and accepts services.\n"
                           "Annual contracts use prior and independent quotes. The annual cap is not an order.\n"
                           "The schedule depends on maintenance and the permit.")
        source = pdf.tobytes()
    return source, DocumentOrchestrator(MixedText()).analyse_pdf(
        source, report_outline=load_outline("investment-review"))


def test_measured_text_reuses_space_at_the_same_font_size_and_exact_sources():
    assert 200 < len(PARAGRAPHS[1]) <= 240
    lines = [body_lines(p, False) for p in PARAGRAPHS]
    assert lines == [3, 5, 3]
    heights = text_heights(PARAGRAPHS)
    assert sum(heights) == pytest.approx(4.27) and heights[1] > heights[0]
    source, result = mixed_text_report()
    assert is_complete(result), result.failure_details
    deck = Presentation(io.BytesIO(build_presentation(result, source_pdf=source)))
    verify_guided_export(deck, result)
    boxes = {s.name: s for s in deck.slides[1].shapes}
    for i, original in enumerate(PARAGRAPHS):
        shape = boxes[f"composed:text-{i}"]
        assert shape.text.replace("\v", "") == original
        assert shape.text_frame.paragraphs[0].font.size.pt == 16
        assert shape.height >= Inches(.33 * lines[i]) - 1
        after = boxes[f"composed:text-{i+1}"] if i < 2 else boxes["composed:footer"]
        assert shape.top + shape.height < after.top


def test_reject_overfull_body_and_oversized_single_claim():
    with pytest.raises(ValueError, match="12 in total"):
        text_heights([PARAGRAPHS[1]] * 3)
    with pytest.raises(ValueError, match="5 lines"):
        text_heights(["文" * 205, "短句"])
    with pytest.raises(ValidationError):
        Point(label="范围", text="A" * 241, kind="fact", references=["P1.1"])
