"""Fictitious evidence for the offline two-chart rehearsal; no issuer documents or network."""
import json

import pymupdf

from adaptive_document_agent.models.outline import Point, RowChoice
from tests.test_guided_category_pages import CategoryGateway
from tests.test_guided_exhibits import financial_paper
from tests.test_guided_printed_figures import RANK


def rehearsal_paper(extra=2):
    with pymupdf.open(stream=financial_paper(extra), filetype="pdf") as pdf:
        pdf.new_page().insert_text((35, 60), RANK, fontname="cour", fontsize=10)
        schedule = pdf.new_page()
        for i, (margin, content) in enumerate([
            (40, "Estimated net proceeds of GBP80.0 thousand. Allocation is subject to operating permits."),
            (50, "1. 60.0% of the budget, or GBP48.0 thousand for transport, comprising:"),
            (75, "(1) 40.0% of the budget, or GBP32.0 thousand for new buses."),
            (75, "(2) 20.0% of the budget, or GBP16.0 thousand for bus maintenance."),
            (50, "2. 25.0% of the budget, or GBP20.0 thousand for terminals."),
            (50, "3. 10.0% of the budget, or GBP8.0 thousand for training."),
            (50, "4. 5.0% of the budget, or GBP4.0 thousand for working capital."),
        ]):
            schedule.insert_text((margin, 55+26*i), content, fontname="cour", fontsize=10)
        pg = pdf.new_page()
        pg.insert_text((50, 140), "CONSOLIDATED STATEMENTS OF FINANCIAL POSITION")
        pg.insert_text((250, 175), "As at December 31,")
        for x, year in [(245, "2021"), (340, "2022"), (440, "2023")]:
            pg.insert_text((x, 195), year)
        pg.insert_text((285, 215), "(RMB in thousands)")
        data = [
            ["Cash and cash equivalents", "37,000", "34,200", "28,000"],
            ["Current assets", "71,000", "76,000", "80,000"],
            ["Borrowings", "12,000", "18,000", "23,000"],
            ["Current liabilities", "35,000", "43,000", "57,000"],
            ["Net current assets", "36,000", "33,000", "23,000"],
        ]
        for i, row in enumerate(data):
            for x, value in zip([50, 245, 340, 440], row, strict=True):
                pg.insert_text((x, 240 + 20*i), value)
        return pdf.tobytes()


class RehearsalGateway(CategoryGateway):
    def generate_structured(self, messages, schema, **kwargs):
        packet = json.loads(messages[1]["content"].split("\n")[1])
        answer = super().generate_structured(messages, schema, **kwargs)
        if schema.__name__ == "OutlineRoutes":
            for route in answer.routes:
                if route.key == "position":
                    route.primary = [self.primary+4]
        if schema.__name__ != "OutlineCopy":
            return answer
        page = answer.pages[0]
        labels = None
        if page.key == "market":
            page.headline = "东部客运市场预计继续领先，中部尚无可比基期"
            labels = [
                ("增长来源", "东部的基期票务销售额高于西部，预测增速也更快。若两地需求依照预测增长，东部将继续贡献更大规模的票务收入。"),
                ("预测限制", "原表只列出中部的期末预测值，未列可比基期及复合增速。区域市场预测不能直接代表企业实际取得的订单。"),
            ]
        elif page.key == "proceeds":
            page.figure.title = "预计净募资额"
            page.figure.labels = ["交通投入", "场站建设", "人员培训", "营运资金"]
            page.figure.detail_labels = ["购置客车", "车辆维护"]
            page.headline = "交通投入占计划募资的大部分，购车预算高于车辆维护"
            labels = [
                ("投入重心", "购车预算高于维护预算。前者用于添置新车，后者用于维护车辆，两个分项共同构成交通投入，不能与该项重复相加。"),
                ("落实条件", "资金分配取决于运营许可。若审批晚于预期，车辆采购和场站配套的时间可能错位，后续应核对许可和实际付款进度。"),
            ]
        elif page.key == "position":
            choices = {raw[1]: raw[0] for grid in packet["grids"] for raw in grid["choices"]}
            if "Current assets" not in choices:
                raise AssertionError(list(choices))
            page.rows = [RowChoice(row=choices[original], label=label) for original, label in [
                ("Current assets", "流动资产"), ("Current liabilities", "流动负债")]]
            page.headline = "流动负债增长快于流动资产，短期偿债缓冲收窄"
            labels = [
                ("营运资金承压", "流动资产连续上升，但流动负债增长更快，净流动资产逐年下降。仅看资产规模会高估公司偿还短期债务的余地。"),
                ("现金可用性", "现金及现金等价物逐年减少，借款却在增加。判断短期偿债压力还需核对借款期限、受限资金和其他流动资产的回收时间。"),
            ]
        if labels:
            target = self.primary + {"market": 2, "proceeds": 3, "position": 4}[page.key]
            refs = list(next(p for p in packet["original"] if p["page"] == target)["passages"])
            page.points = [Point(label=title, text=text, references=refs, kind="interpretation")
                           for title, text in labels]
        return answer
