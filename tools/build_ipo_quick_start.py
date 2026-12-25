"""Build the public Chinese quick-start PDF from checked-in brand assets.

Run from the project root with PyMuPDF and ReportLab. Use installed TTF/TTC
fonts via --regular / --bold when the Windows fonts are unavailable. Only
the glyphs used in the document are embedded. No document or model access.
"""
from argparse import ArgumentParser
from io import BytesIO
from pathlib import Path

import pymupdf as fitz
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "adaptive_document_agent/ui/assets/fourier-logo.svg"
URL = "https://ipo-insight.streamlit.app/"
DEST = ROOT / "static/IPO_Insight_Quick_Start_CN.pdf"
BLACK, GREY, RULE, PAPER = "#000000", "#48484F", "#DBDCDC", "#F6F7F7"
PURPLE, WHITE = "#7A24FD", "#FFFFFF"
W, H = A4
X, R = 44, W - 44


class Guide:
    def __init__(self):
        self.stream = BytesIO()
        self.c = Canvas(self.stream, pagesize=A4, invariant=True, pageCompression=1)
        self.c.setTitle("IPO Insight · 零基础上手手册")
        self.c.setAuthor("FOURIER 傅利叶")
        self.c.setCreator("IPO Insight")
        self.links = []

    def text(self, x, top, value, size=11, face="body", color=BLACK, *, limit=R, right=False):
        width = pdfmetrics.stringWidth(value, face, size)
        if right:
            x -= width
        if x < X - .1 or x + width > limit + .1 or not 12 < top < H - 12:
            raise ValueError(f"Text outside its column ({x + width:.1f} vs {limit:.1f}) {value}")
        self.c.setFillColor(HexColor(color))
        self.c.setFont(face, size)
        self.c.drawString(x, H - top, value)
        return width

    def paragraph(self, x, top, *lines, color=GREY, size=11, step=19, limit=R):
        for i, line in enumerate(lines):
            self.text(x, top + i * step, line, size, color=color, limit=limit)

    def rule(self, y, left=X, right=R, color=RULE, weight=.65):
        self.c.setLineWidth(weight)
        self.c.setStrokeColor(HexColor(color))
        self.c.line(left, H - y, right, H - y)

    def box(self, left, top, right, bottom, color):
        self.c.setFillColor(HexColor(color))
        self.c.rect(left, H - bottom, right - left, bottom - top, fill=1, stroke=0)

    def page(self, index, title, subtitle):
        self.text(165, 56, "IPO Insight", 12.5, "bold")
        self.text(R, 56, "零基础上手手册", 10.5, color=GREY, right=True)
        self.rule(80)
        self.text(X, 135, title, 28, "bold")
        self.text(X, 163, subtitle, 12, color=GREY)
        self.rule(776)
        width = self.text(X, 800, "ipo-insight.streamlit.app", 10, "bold", PURPLE)
        self.links.append((index - 1, (X, 784, X + width + 3, 808)))
        self.text(R, 800, f"0{index}  /  02", 10, "bold", right=True)

    def step(self, index, top, title, *lines):
        self.rule(top - 24)
        self.text(X, top + 6, f"0{index}", 19, "bold", PURPLE)
        self.text(109, top + 4, title, 15, "bold")
        self.paragraph(109, top + 30, *lines)

    def start(self):
        self.page(1, "上传招股书，自动开始分析", "线上版无需登录，也无需填写 API Key。准备一份 PDF 即可。")
        self.box(X, 193, R, 268, PURPLE)
        self.text(X + 20, 222, "打开 IPO Insight", 14, "bold", WHITE)
        self.text(X + 20, 249, "ipo-insight.streamlit.app", 12, "body", WHITE)
        self.c.setLineWidth(2.1)
        self.c.setStrokeColor(HexColor(WHITE))
        self.c.setLineCap(1)
        for a, b, c, d in [(R-47, 240, R-28, 221), (R-46, 221, R-28, 221), (R-28, 221, R-28, 239)]:
            self.c.line(a, H - b, c, H - d)
        self.links.append((0, (X, 193, R, 268)))
        self.step(1, 323, "点击 Upload 或拖入 PDF",
                  "每次上传一份文件。上传后系统会把文档内容发送至 OpenAI 进行分析，",
                  "请先确认你有权分享这份文件。")
        self.step(2, 439, "保持页面打开，查看当前进度",
                  "系统会自动提取原文、核对数字、撰写报告并检查 PPT。默认无需再点开始。",
                  "分析期间请勿刷新或重复上传。进度条会显示当前阶段和完成百分比。")
        self.step(3, 555, "下载演示文稿和研究报告",
                  "检查通过后，点击「下载演示文稿」获取可编辑的 PPT。要保存 PDF 报告，",
                  "先点「生成研究报告」，再点「下载研究报告」。可在幻灯片备注中核对原文。",
                  "展开「分析数据与其他格式」，可保存报告原文、提取数据和分析记录。")
        self.box(X, 662, R, 751, PAPER)
        self.text(X + 17, 688, "想指定研究重点？请在上传前设置", 12, "bold")
        self.paragraph(X + 17, 712,
                       "展开「分析设置」，写下想了解的问题和输出语言，例如“用中文说明毛利变化的原因”。",
                       "如开启「先确认分析页码」，上传后还要查看并确认范围，才会继续深入分析。",
                       size=10.4, limit=R - 12)
        self.c.showPage()

    def usage(self):
        self.page(2, "查看费用，处理未完成的分析", "分析成功或中途停止后，都可以在「模型用量」查看本次任务的记录。")
        self.text(X, 211, "如何读懂费用表", 16, "bold")
        self.rule(226)
        for i, (model, role) in enumerate([
            ("Luna", "提取原文数据和页码，整理基础信息。"),
            ("Terra", "核对指标口径，复查存在争议的证据。"),
            ("Sol", "规划研究报告，复核关键结论和演示逻辑。"),
        ]):
            y = 251 + 36 * i
            self.text(X, y, model, 12, "bold", PURPLE)
            self.text(147, y, role, 11)
            self.rule(y + 11)
        self.paragraph(X, 361,
                       "输入 Token 是模型收到的内容量，输出 Token 包含推理用量。每行列出调用次数、输入、",
                       "输出和估算费用。底部为总计，单位是美元（USD）。点击「查看调用明细」可下载 CSV。",
                       "“未调用”表示本次没有向该模型发出请求。缺失计量显示为“—”，已知下限以“≥”标记。")
        self.box(X, 420, R, 490, PAPER)
        self.text(X + 16, 444, "费用由站点承担，每份 PDF 上限 US$5", 12, "bold")
        self.paragraph(X + 16, 469, "重试和编辑共用额度。页面按本次任务的用量估算，实际费用以服务商账单为准。",
                       size=10.5, limit=R - 12)
        self.text(X, 539, "进度停住或无法下载时", 16, "bold")
        self.rule(554)
        for i, (title, first, second) in enumerate([
            ("分析未完成", "如有「重试分析」，在原页面点击一次即可复用已完成的工作。",
             "若额度不足，请保存已有数据。重复上传可能增加费用。"),
            ("PPT 未通过检查", "先保存可用的报告和分析数据，展开「查看 PPT 导出问题」。",
             "如果分析已完成，可在「编辑与导出设置」中仅重新生成 PPT。"),
            ("需要排查故障", "点击「下载分析数据」保存 JSON。若链接失效，点「刷新链接」。",
             "文件可能包含原文、模型回复和诊断信息，请仅与获授权的人分享。"),
        ]):
            y = 579 + 66 * i
            self.text(X, y, title, 11, "bold", limit=161)
            self.paragraph(164, y, first, second, size=10.5, step=18)
            if i < 2:
                self.rule(y + 39)
        self.c.showPage()

    def save(self, filename):
        self.c.save()
        with fitz.open(stream=self.stream.getvalue(), filetype="pdf") as doc, fitz.open(BRAND) as svg:
            with fitz.open(stream=svg.convert_to_pdf(), filetype="pdf") as mark:
                for page in doc:
                    page.show_pdf_page(fitz.Rect(X - 9, 30, X + 101.4, 70.8), mark, 0)
                for page, rect in self.links:
                    doc[page].insert_link(dict(kind=fitz.LINK_URI, uri=URL, **{"from": fitz.Rect(rect)}))
            doc.save(filename, garbage=4, deflate=True, no_new_id=True)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--regular", default="C:/Windows/Fonts/msyh.ttc")
    parser.add_argument("--bold", default="C:/Windows/Fonts/msyhbd.ttc")
    parser.add_argument("--output", type=Path, default=DEST)
    args = parser.parse_args()
    pdfmetrics.registerFont(TTFont("body", args.regular, subfontIndex=0))
    pdfmetrics.registerFont(TTFont("bold", args.bold, subfontIndex=0))
    guide = Guide()
    guide.start()
    guide.usage()
    guide.save(args.output)
